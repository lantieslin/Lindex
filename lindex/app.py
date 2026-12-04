"""Lindex v1.0 GUI (PySide6).

版面：經典四欄＋頂端搜尋列：
  ①科目/檔案 ②標籤 ③段落 ④全文/編輯
- 左疊固定 300px,科目/標籤等寬等高(水平分隔可拖, QSplitter vertical)
- 左|中固定貼齊(無拖曳);段落|全文垂直分隔可拖(QSplitter horizontal)
- 編輯區隨右欄伸縮;標籤點擊篩選(多選 AND)

圖示: 任何代表 Lindex 的圖示都必須使用 Lindex.ico (視窗/工作列/對話框).
"""
from __future__ import annotations
import os
import re
import shutil
import sys
import traceback
from datetime import datetime
from pathlib import Path

from lindex import db as dbmod, service as svc, dictfix

DEFAULT_FONT_PT = 12
MIN_FONT_PT = 9
MAX_FONT_PT = 22

APP_QSS = """
QPushButton {
  padding: 4px 10px;
  border: 1px solid #c9cdd4;
  border-radius: 4px;
  background: #ffffff;
  color: #1f2329;
}
QPushButton:hover {
  background: #f2f3f5;
  border-color: #a9aeb8;
}
QPushButton:pressed {
  background: #e5e6eb;
}
QPushButton:disabled {
  background: #f7f8fa;
  color: #a9aeb8;
  border-color: #e5e6eb;
}
QPushButton[role="primary"] {
  background: #b3541e;
  color: #ffffff;
  border: 1px solid #9c4616;
  font-weight: 600;
}
QPushButton[role="primary"]:hover {
  background: #9c4616;
}
QPushButton[role="primary"]:disabled {
  background: #e3b89f;
  border-color: #e3b89f;
  color: #ffffff;
}
QPushButton[role="danger"] {
  background: #fff5f5;
  color: #b42318;
  border: 1px solid #f5c2c0;
}
QPushButton[role="danger"]:hover {
  background: #b42318;
  color: #ffffff;
  border-color: #b42318;
}
QPushButton[role="danger"]:disabled {
  background: #f7f8fa;
  color: #a9aeb8;
  border-color: #e5e6eb;
}
QLineEdit, QComboBox, QTextEdit, QListWidget, QTreeWidget {
  border: 1px solid #d0d5dd;
  border-radius: 4px;
  background: #ffffff;
}
QLineEdit:focus, QComboBox:focus, QTextEdit:focus {
  border: 1px solid #b3541e;
}
QGroupBox {
  font-weight: 600;
  border: 1px solid #d0d5dd;
  border-radius: 6px;
  margin-top: 10px;
  padding-top: 8px;
}
QGroupBox::title {
  subcontrol-origin: margin;
  left: 10px;
  padding: 0 4px;
}
"""


def clamp_font_pt(pt: int) -> int:
    return max(MIN_FONT_PT, min(MAX_FONT_PT, int(pt)))


def _base_dir() -> Path:
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return Path(__file__).resolve().parent.parent


def find_icon() -> str | None:
    cands = [
        _base_dir() / "Lindex.ico",
        Path(__file__).resolve().parent.parent / "Lindex.ico",
        Path.cwd() / "Lindex.ico",
    ]
    for c in cands:
        if c.exists():
            return str(c)
    return None


def resolve_db_path() -> Path:
    env = os.environ.get("Lindex_DB")
    if env:
        return Path(env)
    return dbmod.default_db_path()


def import_log_path(db_path: Path | None = None) -> Path:
    base = (db_path or resolve_db_path()).parent
    return base / "import.log"


def write_import_log(file_path: str, detail: str, exc: BaseException | None = None,
                     db_path: Path | None = None) -> Path:
    lp = import_log_path(db_path)
    lp.parent.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    lines = [f"[{ts}] file={file_path}", detail]
    if exc is not None:
        lines.append("".join(traceback.format_exception(type(exc), exc, exc.__traceback__)).rstrip())
    lines.append("-" * 60)
    with lp.open("a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    return lp


def format_para_item(r: dict, keywords: list[str], tags: list[dict] | None = None) -> str:
    fn = r.get("display_name") or os.path.basename(r.get("path") or "")
    pg = f"p.{r.get('page_no')}" if r.get("page_no") else "—"
    ord_val = r.get("ord")
    num = f"・第{int(ord_val) + 1}段" if ord_val is not None else ""
    tagtxt = (" #" + " #".join(t["name"] for t in (tags or []))) if tags else ""
    body = snippet(r["text"], keywords) if keywords else (r.get("text") or "").strip()
    return f"[{r.get('subject') or ''}] {fn}・{pg}{num}{tagtxt}\n{body}"


def parse_query(q: str) -> list[list[str]]:
    """空白=AND, |=OR, 支援 "片語" 引號."""
    q = (q or "").strip()
    if not q:
        return []
    ors: list[list[str]] = []
    for part in re.split(r"[|｜]", q):
        toks = []
        for m in re.finditer(r'"([^"]+)"|“([^”]+)”|\'([^\']+)\'|(\S+)', part):
            tok = m.group(1) or m.group(2) or m.group(3) or m.group(4)
            tok = (tok or "").strip()
            if tok:
                toks.append(tok)
        if toks:
            ors.append(toks)
    return ors


def snippet(text: str, keywords: list[str], width: int = 100) -> str:
    t = (text or "").replace("\n", " ")
    if not keywords:
        return t[:width] + ("…" if len(t) > width else "")
    low = t.lower()
    idx, hit = -1, ""
    for k in keywords:
        i = low.find(k.lower())
        if i >= 0 and (idx < 0 or i < idx):
            idx, hit = i, k
    if idx < 0:
        return t[:width] + ("…" if len(t) > width else "")
    half = width // 2
    s = max(0, idx - half)
    e = min(len(t), s + width)
    s = max(0, e - width)
    frag = t[s:e]
    if s > 0:
        frag = "…" + frag
    if e < len(t):
        frag = frag + "…"
    return frag


class MainWindow:
    def __init__(self):
        from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout,
                                       QHBoxLayout, QListWidget, QTextEdit, QLineEdit,
                                       QPushButton, QComboBox, QFileDialog, QMessageBox,
                                       QInputDialog, QTreeWidget, QTreeWidgetItem,
                                       QSplitter, QLabel, QAbstractItemView, QCompleter,
                                       QDialog, QDialogButtonBox, QListWidgetItem,
                                       QStatusBar, QMenu, QProgressDialog, QGroupBox)
        from PySide6.QtGui import QIcon, QTextCharFormat, QBrush, QColor
        from PySide6.QtCore import Qt, QSettings
        self._Q = dict(QApplication=QApplication, QMainWindow=QMainWindow, QWidget=QWidget,
                       QVBoxLayout=QVBoxLayout, QHBoxLayout=QHBoxLayout, QListWidget=QListWidget,
                       QTextEdit=QTextEdit, QLineEdit=QLineEdit, QPushButton=QPushButton,
                       QComboBox=QComboBox, QFileDialog=QFileDialog, QMessageBox=QMessageBox,
                       QInputDialog=QInputDialog, QTreeWidget=QTreeWidget,
                       QTreeWidgetItem=QTreeWidgetItem, QSplitter=QSplitter, QLabel=QLabel,
                       QAbstractItemView=QAbstractItemView, QCompleter=QCompleter,
                       QDialog=QDialog, QDialogButtonBox=QDialogButtonBox,
                       QListWidgetItem=QListWidgetItem, QStatusBar=QStatusBar,
                       QMenu=QMenu, QProgressDialog=QProgressDialog, QGroupBox=QGroupBox,
                       QIcon=QIcon, QTextCharFormat=QTextCharFormat, QBrush=QBrush,
                       QColor=QColor, Qt=Qt)
        # Windows 工作列圖示分組 + 全程式圖示一律 Lindex.ico
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Lindex.v1")
        except Exception:
            pass
        app = QApplication.instance() or QApplication(sys.argv)
        self.app = app
        self.app.setStyleSheet(APP_QSS)
        self._settings = QSettings("Lindex", "Lindex")
        icon_path = find_icon()
        self._icon_path = icon_path
        if icon_path:
            app.setWindowIcon(QIcon(icon_path))
        self.DB_PATH = resolve_db_path()
        self.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        self.con = dbmod.connect(self.DB_PATH)
        self._rows: list[dict] = []
        self._keywords: list[str] = []
        self._undo: list[dict] = []  # paragraph delete stack (Ctrl+Z還原)

        w = QMainWindow()
        w.setWindowTitle("Lindex v1.0")
        if icon_path:
            w.setWindowIcon(QIcon(icon_path))
        w.resize(1280, 800)

        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        # ---- 頂端搜尋列 ----
        top = QHBoxLayout()
        self.logo = QLabel("Lindex v1")
        self.logo.setStyleSheet("font-weight:700;")
        if icon_path:
            from PySide6.QtGui import QPixmap
            pm = QPixmap(icon_path).scaledToHeight(24)
            self.logo.setPixmap(pm)
            self.logo.setToolTip("Lindex v1")
        else:
            self.logo.setText("Lindex v1")
        self.q = QLineEdit()
        self.q.setClearButtonEnabled(True)
        self.q.setPlaceholderText("關鍵字（空白＝AND，|＝OR，\"片語\"可查精確詞）")
        self.q.setToolTip("支援簡繁互通：空白＝AND、|＝OR、\"片語\"＝精確比對；Ctrl+F 聚焦")
        self.subject_combo = QComboBox()
        self.subject_combo.setMinimumWidth(140)
        self.btn_search = QPushButton("搜尋")
        self.btn_search.setProperty("role", "primary")
        self.btn_import = QPushButton("匯入檔案")
        self.btn_import_dir = QPushButton("匯入資料夾")
        self.btn_import_dir.setToolTip("匯入資料夾第一層支援的文件檔，科目名稱採用資料夾名稱")
        self.btn_font_dec = QPushButton("A-")
        self.btn_font_dec.setToolTip("縮小字級 (Ctrl+-)")
        self.btn_font_reset = QPushButton(f"{DEFAULT_FONT_PT}pt")
        self.btn_font_reset.setToolTip(f"重設預設字級 {DEFAULT_FONT_PT}pt (Ctrl+0)")
        self.btn_font_inc = QPushButton("A+")
        self.btn_font_inc.setToolTip("放大字級 (Ctrl++)")
        self.btn_settings = QPushButton("設定")
        top.addWidget(self.logo)
        top.addWidget(self.q, 1)
        top.addWidget(self.subject_combo)
        top.addWidget(self.btn_search)
        top.addWidget(self.btn_import)
        top.addWidget(self.btn_import_dir)
        top.addWidget(self.btn_font_dec)
        top.addWidget(self.btn_font_reset)
        top.addWidget(self.btn_font_inc)
        top.addWidget(self.btn_settings)
        root.addLayout(top)

        self.hint = QLabel("")
        self.hint.setStyleSheet("color:#888;")
        root.addWidget(self.hint)

        # ---- 主區: 左疊(依字級調整寬度) | 中右Splitter(段落|全文) ----
        mid = QHBoxLayout()
        mid.setSpacing(6)

        # 左疊: 科目/檔案(上) + 標籤(下),等寬等高,水平分隔可拖
        self.left = QSplitter(Qt.Vertical)
        self.left.setFixedWidth(300)
        subj_wrap = QWidget()
        subj_lay = QVBoxLayout(subj_wrap)
        subj_lay.setContentsMargins(8, 8, 8, 8)
        subj_head = QHBoxLayout()
        subj_head.addWidget(QLabel("① 科目 / 檔案"))
        self.btn_subj_add = QPushButton("＋科目")
        self.btn_subj_rename = QPushButton("改名")
        self.btn_subj_del = QPushButton("刪除")
        self.btn_subj_del.setProperty("role", "danger")
        for b in (self.btn_subj_add, self.btn_subj_rename, self.btn_subj_del):
            subj_head.addWidget(b)
        subj_lay.addLayout(subj_head)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["科目 / 檔案"])
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        subj_lay.addWidget(self.tree, 1)
        file_btns = QHBoxLayout()
        self.btn_file_move = QPushButton("改檔科目")
        self.btn_file_del = QPushButton("刪檔")
        self.btn_file_del.setProperty("role", "danger")
        file_btns.addWidget(self.btn_file_move)
        file_btns.addWidget(self.btn_file_del)
        subj_lay.addLayout(file_btns)

        tag_wrap = QWidget()
        tag_lay = QVBoxLayout(tag_wrap)
        tag_lay.setContentsMargins(8, 8, 8, 8)
        tag_head = QHBoxLayout()
        tag_head.addWidget(QLabel("② 標籤（多選＝AND交集）"))
        self.btn_tag_manage = QPushButton("管理")
        self.btn_tag_clear = QPushButton("清除篩選")
        tag_head.addWidget(self.btn_tag_manage)
        tag_head.addWidget(self.btn_tag_clear)
        tag_lay.addLayout(tag_head)
        self.tag_list = QListWidget()
        self.tag_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        tag_lay.addWidget(self.tag_list, 1)
        self.left.addWidget(subj_wrap)
        self.left.addWidget(tag_wrap)
        self.left.setSizes([400, 400])
        self.left.setChildrenCollapsible(False)
        mid.addWidget(self.left)

        # 段落 | 全文 (垂直分隔可拖 = horizontal splitter)
        self.split = QSplitter(Qt.Horizontal)
        para_wrap = QWidget()
        para_lay = QVBoxLayout(para_wrap)
        para_lay.setContentsMargins(8, 8, 8, 8)
        para_head = QHBoxLayout()
        para_head.addWidget(QLabel("③ 段落"))
        self.btn_para_add = QPushButton("＋空段")
        para_head.addWidget(self.btn_para_add)
        para_lay.addLayout(para_head)
        self.list = QListWidget()
        self.list.setWordWrap(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.list.setSpacing(2)
        para_lay.addWidget(self.list, 1)
        self.empty_label = QLabel("")
        self.empty_label.setAlignment(Qt.AlignCenter)
        self.empty_label.setWordWrap(True)
        self.empty_label.setStyleSheet("color:#667085; padding: 24px;")
        self.empty_label.hide()
        para_lay.addWidget(self.empty_label, 1)

        edit_wrap = QWidget()
        edit_lay = QVBoxLayout(edit_wrap)
        edit_lay.setContentsMargins(8, 8, 8, 8)
        self.edit_head = QLabel("④ 全文 / 編輯")
        edit_lay.addWidget(self.edit_head)
        self.editor = QTextEdit()
        self.editor.setUndoRedoEnabled(True)
        self.editor.setMinimumWidth(260)
        self.editor.setPlaceholderText("請從左側點選段落以檢視或編輯全文…")
        edit_lay.addWidget(self.editor, 1)  # 隨右欄伸縮
        ops = QHBoxLayout()
        self.btn_save = QPushButton("儲存段落")
        self.btn_save.setProperty("role", "primary")
        self.btn_save.setToolTip("儲存目前段落修改 (Ctrl+S)")
        self.btn_split = QPushButton("拆分")
        self.btn_insert = QPushButton("插入空段")
        self.btn_del = QPushButton("刪除")
        self.btn_del.setProperty("role", "danger")
        self.btn_addtag = QPushButton("＋標籤")
        self._para_action_btns = (self.btn_save, self.btn_split, self.btn_insert,
                                  self.btn_del, self.btn_addtag)
        for b in self._para_action_btns:
            ops.addWidget(b)
        edit_lay.addLayout(ops)
        self.tag_row = QHBoxLayout()
        self.tag_row.addWidget(QLabel("標籤："))
        self.tag_box = QHBoxLayout()
        self.tag_row.addLayout(self.tag_box)
        self.tag_row.addStretch(1)
        edit_lay.addLayout(self.tag_row)

        self.split.addWidget(para_wrap)
        self.split.addWidget(edit_wrap)
        self.split.setStretchFactor(0, 3)
        self.split.setStretchFactor(1, 2)
        self.split.setSizes([600, 380])
        self.split.setChildrenCollapsible(False)
        mid.addWidget(self.split, 1)
        root.addLayout(mid, 1)

        w.setCentralWidget(central)
        self.status = QStatusBar()
        w.setStatusBar(self.status)
        self.w = w

        # ---- signals ----
        self.btn_search.clicked.connect(self.on_search)
        self.q.returnPressed.connect(self.on_search)
        self.q.textChanged.connect(lambda t: self.on_search() if (t == "" and self._keywords) else None)
        self.btn_import.clicked.connect(self.on_import)
        self.btn_import_dir.clicked.connect(self.on_import_dir)
        self.btn_settings.clicked.connect(self.on_settings)
        self.btn_subj_add.clicked.connect(self.on_subj_add)
        self.btn_subj_rename.clicked.connect(self.on_subj_rename)
        self.btn_subj_del.clicked.connect(self.on_subj_del)
        self.btn_file_move.clicked.connect(self.on_file_move)
        self.btn_file_del.clicked.connect(self.on_file_del)
        self.btn_tag_manage.clicked.connect(self.on_tag_manage)
        self.btn_tag_clear.clicked.connect(lambda: (self.tag_list.clearSelection(), self.on_search()))
        self.tag_list.itemSelectionChanged.connect(self.on_search)
        self.tree.currentItemChanged.connect(lambda *_: self.on_search())
        self.tree.customContextMenuRequested.connect(self.on_tree_context_menu)
        self.subject_combo.currentIndexChanged.connect(lambda *_: self.on_search())
        self.list.currentRowChanged.connect(self.on_select)
        self.btn_save.clicked.connect(self.on_save)
        self.btn_split.clicked.connect(self.on_split)
        self.btn_insert.clicked.connect(self.on_insert)
        self.btn_del.clicked.connect(self.on_del)
        self.btn_addtag.clicked.connect(self.on_tag_add)
        self.btn_para_add.clicked.connect(self.on_para_add_nocontext)
        self.btn_font_dec.clicked.connect(lambda: self._step_font(-1))
        self.btn_font_inc.clicked.connect(lambda: self._step_font(1))
        self.btn_font_reset.clicked.connect(lambda: self._apply_font_pt(DEFAULT_FONT_PT))
        # Ctrl+Z 還原被刪除段落;Ctrl+S 儲存;Ctrl+F 聚焦搜尋;Ctrl++/Ctrl+-/Ctrl+0 縮放字級
        from PySide6.QtGui import QShortcut, QKeySequence
        QShortcut(QKeySequence("Ctrl+Z"), w, activated=self.on_undo)
        QShortcut(QKeySequence("Ctrl+S"), w, activated=self.on_save)
        QShortcut(QKeySequence("Ctrl+F"), w, activated=self.q.setFocus)
        QShortcut(QKeySequence("Ctrl++"), w, activated=lambda: self._step_font(1))
        QShortcut(QKeySequence("Ctrl+="), w, activated=lambda: self._step_font(1))
        QShortcut(QKeySequence("Ctrl+-"), w, activated=lambda: self._step_font(-1))
        QShortcut(QKeySequence("Ctrl+0"), w, activated=lambda: self._apply_font_pt(DEFAULT_FONT_PT))

        try:
            saved_pt = int(self._settings.value("ui/font_pt", DEFAULT_FONT_PT))
        except (TypeError, ValueError):
            saved_pt = DEFAULT_FONT_PT
        self._apply_font_pt(saved_pt, persist=False)

        self.refresh_all(select_last=False)
        self._update_status("就緒")

    # ---------- font scaling ----------
    def _step_font(self, delta: int):
        self._apply_font_pt(self._font_pt + delta)

    def _apply_font_pt(self, pt: int, persist: bool = True):
        pt = clamp_font_pt(pt)
        self._font_pt = pt
        f = self.app.font()
        f.setPointSize(pt)
        self.app.setFont(f)
        self.w.setFont(f)
        self.editor.setFont(f)
        if self._icon_path:
            from PySide6.QtGui import QPixmap
            self.logo.setPixmap(QPixmap(self._icon_path).scaledToHeight(max(24, int(pt * 2))))
        else:
            lf = self.app.font()
            lf.setPointSize(pt + 3)
            lf.setBold(True)
            self.logo.setFont(lf)
        self.left.setFixedWidth(max(300, int(pt * 29)))
        self.btn_font_reset.setText(f"{pt}pt")
        self.list.doItemsLayout()
        if persist:
            self._settings.setValue("ui/font_pt", pt)

    # ---------- data refresh ----------
    def _selected_subject(self) -> str | None:
        t = self.subject_combo.currentText().strip()
        if not t or t == "全部科目":
            return None
        return t

    def _selected_tags(self) -> list[str]:
        return [i.text().split(" (")[0] for i in self.tag_list.selectedItems()]

    def _selected_file_id(self) -> int | None:
        it = self.tree.currentItem()
        if it is None:
            return None
        fid = it.data(0, self._Q["Qt"].UserRole)
        return int(fid) if fid else None

    def refresh_all(self, select_last: bool = False):
        self._refresh_subjects()
        self._refresh_tree()
        self._refresh_tags()
        self.on_search()

    def _refresh_subjects(self):
        cur = self._selected_subject()
        subs = dbmod.list_subjects(self.con)
        self.subject_combo.blockSignals(True)
        self.subject_combo.clear()
        self.subject_combo.addItem("全部科目")
        for s in subs:
            self.subject_combo.addItem(s["name"])
        if cur:
            i = self.subject_combo.findText(cur)
            if i >= 0:
                self.subject_combo.setCurrentIndex(i)
        self.subject_combo.blockSignals(False)

    def _refresh_tree(self):
        Qt = self._Q["Qt"]
        self.tree.blockSignals(True)
        self.tree.clear()
        for s in dbmod.list_subjects(self.con):
            top = self._Q["QTreeWidgetItem"]([f"{s['name']} ({s['files']}檔/{s['paras']}段)"])
            top.setData(0, Qt.UserRole, None)
            top.setExpanded(True)
            for f in dbmod.list_files(self.con, s["name"]):
                badge = f["status"] if f["status"] != "parsed" else f"{f['paras']}段"
                child = self._Q["QTreeWidgetItem"]([f"{f['name']} [{badge}]"])
                child.setData(0, Qt.UserRole, f["id"])
                child.setToolTip(0, f"{f['path']}\n{f['parser']} {f['status']} {f['error']}")
                top.addChild(child)
            self.tree.addTopLevelItem(top)
        self.tree.blockSignals(False)

    def _refresh_tags(self):
        keep = set(self._selected_tags())
        self.tag_list.blockSignals(True)
        self.tag_list.clear()
        for t in dbmod.list_all_tags(self.con):
            item = self._Q["QListWidgetItem"](f"{t['name']} ({t['count']})")
            self.tag_list.addItem(item)
            if t["name"] in keep:
                item.setSelected(True)
        self.tag_list.blockSignals(False)
        # autocomplete for tag input
        names = [t["name"] for t in dbmod.list_all_tags(self.con)]
        self._tag_completer = self._Q["QCompleter"](names)
        self._tag_completer.setCaseSensitivity(self._Q["Qt"].CaseInsensitive)

    def _update_status(self, msg: str):
        self.status.showMessage(f"{msg} ｜ DB:{self.DB_PATH} ｜圖示:Lindex.ico")

    def _run_busy(self, status_msg: str, fn):
        Q = self._Q
        self._update_status(status_msg)
        Q["QApplication"].setOverrideCursor(Q["Qt"].WaitCursor)
        Q["QApplication"].processEvents()
        try:
            return fn()
        finally:
            Q["QApplication"].restoreOverrideCursor()

    def _set_editor_empty(self):
        self.editor.blockSignals(True)
        self.editor.clear()
        self.editor.setExtraSelections([])
        self.editor.blockSignals(False)
        self.edit_head.setText("④ 全文 / 編輯")
        while self.tag_box.count():
            item = self.tag_box.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for b in self._para_action_btns:
            b.setEnabled(False)

    # ---------- search ----------
    def on_search(self, keep_pid: int | None = None):
        ors = parse_query(self.q.text())
        subj = self._selected_subject()
        tags = self._selected_tags()
        fid = self._selected_file_id()
        # tree subject node selected -> derive subject
        it = self.tree.currentItem()
        if fid is None and it is not None and it.parent() is None:
            m = re.match(r"^(.*) \(\d+檔", it.text(0))
            if m and m.group(1) != "全部科目":
                subj = m.group(1)
        out, seen = [], set()
        if not ors:
            out = self._list_filtered(subj, tags, fid, limit=500)
        else:
            for ands in ors:
                group: list[dict] | None = None
                for k in ands:
                    cand = dbmod.search(self.con, k, subject=subj, tags=tags or None,
                                       file_id=fid, limit=500)
                    ids = {r["id"] for r in cand}
                    group = cand if group is None else [r for r in group if r["id"] in ids]
                for r in group or []:
                    if r["id"] not in seen:
                        seen.add(r["id"])
                        out.append(r)
            out.sort(key=lambda r: (r.get("path") or "", r.get("page_no") or 0, r.get("ord") or 0))
        self._rows = out
        self._keywords = sorted({k for ands in ors for k in ands}, key=len, reverse=True)
        self.list.blockSignals(True)
        self.list.clear()
        for r in out:
            tg = dbmod.get_tags_for_paragraph(self.con, r["id"])
            self.list.addItem(format_para_item(r, self._keywords, tg))
        self.list.blockSignals(False)
        tagtxt = f"・標籤:{'+'.join(tags)}" if tags else ""
        if out:
            self.empty_label.hide()
            self.list.show()
            self.hint.setText(f"命中 {len(out)} 段・科目:{subj or '全部'}{tagtxt}・點左下標籤可改列相關段・分隔線可拖曳調寬")
            target_row = 0
            if keep_pid is not None:
                for idx, row in enumerate(out):
                    if row["id"] == keep_pid:
                        target_row = idx
                        break
            self.list.setCurrentRow(target_row)
        else:
            self.list.hide()
            self.empty_label.show()
            self._set_editor_empty()
            has_files = bool(dbmod.list_files(self.con))
            if not has_files:
                self.empty_label.setText(
                    "檔案庫目前是空的\n\n"
                    "請點上方「匯入檔案」或「匯入資料夾」開始建立資料，\n"
                    "或至「設定 → 一鍵還原 (DB)」還原既有備份。"
                )
                self.hint.setText("尚無資料・請點上方「匯入檔案」或「匯入資料夾」開始")
            else:
                filters = []
                if self.q.text().strip():
                    filters.append(f"關鍵字「{self.q.text().strip()}」")
                if subj:
                    filters.append(f"科目「{subj}」")
                if tags:
                    filters.append(f"標籤「{'+'.join(tags)}」")
                fdesc = "、".join(filters) if filters else "目前選取項目"
                self.empty_label.setText(
                    f"找不到符合條件的段落\n\n目前篩選：{fdesc}\n"
                    "可試著清除搜尋字詞、切換「全部科目」或點左下「清除篩選」。"
                )
                self.hint.setText(f"命中 0 段・科目:{subj or '全部'}{tagtxt}・可清除搜尋或標籤篩選重試")

    def _list_filtered(self, subj, tags, fid, limit=500):
        sql = ("SELECT p.id, p.text, p.page_no, p.ord, f.path, s.name, f.id, f.display_name"
               " FROM paragraphs p JOIN files f ON f.id=p.file_id"
               " JOIN subjects s ON s.id=f.subject_id WHERE 1=1")
        params: list = []
        if subj:
            sql += " AND s.name=?"; params.append(subj)
        if fid is not None:
            sql += " AND f.id=?"; params.append(fid)
        if tags:
            for t in tags:
                sql += (" AND EXISTS (SELECT 1 FROM paragraph_tags pt JOIN tags tg"
                        " ON tg.id=pt.tag_id WHERE pt.paragraph_id=p.id AND tg.name=?)")
                params.append(t)
        sql += " ORDER BY f.path, p.page_no, p.ord LIMIT ?"
        params.append(limit)
        rows = self.con.execute(sql, params).fetchall()
        return [{"id": r[0], "text": r[1], "page_no": r[2], "ord": r[3],
                 "path": r[4], "subject": r[5], "file_id": r[6],
                 "display_name": r[7]} for r in rows]

    # ---------- select / edit ----------
    def _cur(self):
        i = self.list.currentRow()
        return self._rows[i] if 0 <= i < len(self._rows) else None

    def on_select(self, i):
        if not (0 <= i < len(self._rows)):
            self._set_editor_empty()
            return
        for b in self._para_action_btns:
            b.setEnabled(True)
        r = self._rows[i]
        full = dbmod.get_paragraph(self.con, r["id"])
        txt = full["text"] if full else r["text"]
        self.editor.blockSignals(True)
        self.editor.setPlainText(txt)
        self.editor.blockSignals(False)
        self._highlight()
        pg = f"p.{r.get('page_no')}" if r.get("page_no") else "—"
        ord_val = r.get("ord")
        num = f"・第{int(ord_val) + 1}段" if ord_val is not None else ""
        self.edit_head.setText(f"④ 全文 / 編輯 ｜ {r.get('subject','')}・{pg}{num}")
        self._render_tag_row(r["id"])

    def _highlight(self):
        if not self._keywords:
            return
        Q = self._Q
        extra = []
        for k in self._keywords:
            if not k:
                continue
            cur = self.editor.document().find(k)
            guard = 0
            while not cur.isNull() and guard < 200:
                sel = Q["QTextEdit"].ExtraSelection()
                sel.cursor = cur
                fmt = Q["QTextCharFormat"]()
                fmt.setBackground(Q["QBrush"](Q["QColor"]("#ffe58f")))
                sel.format = fmt
                extra.append(sel)
                cur = self.editor.document().find(k, cur)
                guard += 1
        self.editor.setExtraSelections(extra)

    def _render_tag_row(self, pid: int):
        # clear
        while self.tag_box.count():
            item = self.tag_box.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for t in dbmod.get_tags_for_paragraph(self.con, pid):
            b = self._Q["QPushButton"](f"{t['name']} ×")
            b.setToolTip("點擊移除此標籤")
            b.clicked.connect(lambda _=False, n=t["name"], p=pid: self._on_tag_remove(p, n))
            self.tag_box.addWidget(b)

    def _on_tag_remove(self, pid, name):
        dbmod.remove_tag_from_paragraph(self.con, pid, name)
        self._refresh_tags()
        self._render_tag_row(pid)
        self.on_search()

    def on_save(self):
        r = self._cur()
        if not r:
            return
        pid = r["id"]
        self.con.execute("UPDATE paragraphs SET text=?, edited=1 WHERE id=?",
                         (self.editor.toPlainText(), pid))
        self.con.commit()
        r["text"] = self.editor.toPlainText()
        self.on_search(keep_pid=pid)
        self._update_status(f"已儲存段落 #{pid}（Ctrl+S）")

    def on_del(self):
        r = self._cur()
        if not r:
            return
        Q = self._Q
        ok = Q["QMessageBox"].question(self.w, "刪除", "刪除此段落？（可 Ctrl+Z 還原）")
        if ok != Q["QMessageBox"].StandardButton.Yes:
            return
        full = dbmod.get_paragraph(self.con, r["id"])
        if full:
            self._undo.append(dict(full))
        self.con.execute("DELETE FROM paragraphs WHERE id=?", (r["id"],))
        self.con.commit()
        self._update_status("已刪除（Ctrl+Z 可還原）")
        self._refresh_tags()
        self.on_search()

    def on_undo(self):
        if not self._undo:
            return
        last = self._undo.pop()
        self.con.execute("UPDATE paragraphs SET ord=ord+1 WHERE file_id=? AND ord>=?",
                         (last["file_id"], last["ord"]))
        cur = self.con.execute(
            "INSERT INTO paragraphs(file_id,ord,page_no,text,edited,created_at)"
            " VALUES(?,?,?,?,1,strftime('%s','now'))",
            (last["file_id"], last["ord"], last["page_no"], last["text"]))
        self.con.commit()
        pid = int(cur.lastrowid)
        for t in last.get("tags", []):
            dbmod.add_tag(self.con, pid, t)
        self._update_status("已還原上次刪除")
        self._refresh_tags()
        self.on_search()

    def on_insert(self):
        r = self._cur()
        if r:
            row = self.con.execute("SELECT file_id, ord FROM paragraphs WHERE id=?",
                                   (r["id"],)).fetchone()
            if not row:
                return
            self.con.execute("UPDATE paragraphs SET ord=ord+1 WHERE file_id=? AND ord>?",
                             (row[0], row[1]))
            self.con.execute("INSERT INTO paragraphs(file_id,ord,page_no,text,edited,created_at)"
                             " VALUES(?,?+1,NULL,'',0,strftime('%s','now'))", (row[0], row[1]))
            self.con.commit()
            self.on_search()
        else:
            self.on_para_add_nocontext()

    def on_para_add_nocontext(self):
        fid = self._selected_file_id()
        if fid is None:
            files = dbmod.list_files(self.con, self._selected_subject())
            if not files:
                self._Q["QMessageBox"].information(self.w, "提示", "請先在左欄選擇一個檔案")
                return
            fid = files[0]["id"]
        mx = self.con.execute("SELECT COALESCE(MAX(ord),-1) FROM paragraphs WHERE file_id=?",
                              (fid,)).fetchone()[0]
        self.con.execute("INSERT INTO paragraphs(file_id,ord,page_no,text,edited,created_at)"
                         " VALUES(?,?,NULL,'',1,strftime('%s','now'))", (fid, mx + 1))
        self.con.commit()
        self.on_search()

    def on_split(self):
        r = self._cur()
        if not r:
            return
        import time
        txt = self.editor.toPlainText()
        pos = self.editor.textCursor().position()
        mid = pos if 0 < pos < len(txt) else len(txt) // 2
        row = self.con.execute("SELECT file_id, ord, page_no FROM paragraphs WHERE id=?",
                               (r["id"],)).fetchone()
        if not row:
            return
        self.con.execute("UPDATE paragraphs SET text=?, edited=1 WHERE id=?", (txt[:mid], r["id"]))
        self.con.execute("UPDATE paragraphs SET ord=ord+1 WHERE file_id=? AND ord>?",
                         (row[0], row[1]))
        self.con.execute("INSERT INTO paragraphs(file_id,ord,page_no,text,edited,created_at)"
                         " VALUES(?,?,?, ?,1,?)", (row[0], row[1] + 1, row[2], txt[mid:], time.time()))
        self.con.commit()
        self.on_search()

    def _prompt_tag(self, title: str = "加標籤", exclude: set[str] | None = None) -> str:
        Q = self._Q
        dlg = Q["QDialog"](self.w)
        dlg.setWindowTitle(title)
        if find_icon():
            from PySide6.QtGui import QIcon as _I
            dlg.setWindowIcon(_I(find_icon()))
        lay = Q["QVBoxLayout"](dlg)
        cb = Q["QComboBox"](dlg)
        cb.setEditable(True)
        cb.setInsertPolicy(Q["QComboBox"].InsertPolicy.NoInsert)
        excl = exclude or set()
        cands = [t["name"] for t in dbmod.list_all_tags(self.con) if t["name"] not in excl]
        cb.addItems(cands)
        cb.setCurrentIndex(-1)
        le = cb.lineEdit()
        le.setPlaceholderText("選擇現有標籤，或直接輸入新標籤（Enter 新增）")
        if hasattr(self, "_tag_completer"):
            le.setCompleter(self._tag_completer)
        le.returnPressed.connect(dlg.accept)
        lay.addWidget(cb)
        btns = Q["QDialogButtonBox"](Q["QDialogButtonBox"].Ok | Q["QDialogButtonBox"].Cancel, dlg)
        lay.addWidget(btns)
        btns.accepted.connect(dlg.accept)
        btns.rejected.connect(dlg.reject)
        if dlg.exec():
            return cb.currentText().strip()
        return ""

    def on_tag_add(self):
        r = self._cur()
        if not r:
            return
        existing = {t["name"] for t in dbmod.get_tags_for_paragraph(self.con, r["id"])}
        tag = self._prompt_tag("加標籤", exclude=existing)
        if tag:
            dbmod.add_tag(self.con, r["id"], tag)
            self._refresh_tags()
            self._render_tag_row(r["id"])
            self.on_search()

    # ---------- subjects / files ----------
    def _ask_subject(self, title="科目", cur=""):
        Q = self._Q
        subs = [s["name"] for s in dbmod.list_subjects(self.con)]
        name, ok = Q["QInputDialog"].getItem(self.w, title, "科目（可手打新增，必填）:",
                                             subs or ["未分類"], 0, True)
        if ok and (name or "").strip():
            return name.strip()
        return ""

    def on_subj_add(self):
        name = self._ask_subject("新增科目")
        if name:
            dbmod.ensure_subject(self.con, name)
            self.refresh_all()

    def on_subj_rename(self):
        it = self.tree.currentItem()
        old = None
        if it is not None:
            node = it if it.parent() is None else it.parent()
            m = re.match(r"^(.*) \(\d+檔", node.text(0))
            if m:
                old = m.group(1)
        if not old:
            old = self._selected_subject() or ""
        Q = self._Q
        new, ok = Q["QInputDialog"].getText(self.w, "改名", f"「{old}」改為:", text=old)
        if ok and new.strip():
            if not dbmod.rename_subject(self.con, old, new.strip()):
                Q["QMessageBox"].warning(self.w, "失敗", "改名失敗（名稱已存在或空白）")
            self.refresh_all()

    def on_subj_del(self):
        it = self.tree.currentItem()
        name = None
        if it is not None:
            node = it if it.parent() is None else it.parent()
            m = re.match(r"^(.*) \(\d+檔", node.text(0))
            if m:
                name = m.group(1)
        name = name or self._selected_subject()
        if not name:
            return
        Q = self._Q
        ok = Q["QMessageBox"].question(self.w, "刪除科目",
                                      f"刪除科目「{name}」？其檔案移至「未分類」。")
        if ok == Q["QMessageBox"].StandardButton.Yes:
            dbmod.delete_subject(self.con, name)
            self.refresh_all()

    def on_import(self):
        Q = self._Q
        f, _ = Q["QFileDialog"].getOpenFileName(
            self.w, "匯入", "", "文件 (*.txt *.docx *.pptx *.pdf *.doc *.ppt)")
        if not f:
            return
        subj = self._ask_subject("匯入檔案", self._selected_subject() or "")
        if not subj:
            Q["QMessageBox"].warning(self.w, "科目必填", "請指定科目（可當場新增）")
            return
        try:
            r = self._run_busy(f"正在匯入：{Path(f).name}…", lambda: svc.import_file(self.con, f, subj))
        except Exception as e:  # noqa: BLE001
            lp = write_import_log(f, f"exception: {e}", exc=e, db_path=self.DB_PATH)
            self._update_status(f"匯入失敗：{Path(f).name}")
            Q["QMessageBox"].critical(
                self.w, "匯入失敗", f"匯入失敗：{e}\n\n詳細記錄已寫入：\n{lp}"
            )
            return
        self.refresh_all()
        if r.get("ok") and r.get("status") == "parsed":
            self._update_status(f"匯入成功：{Path(f).name}（{r.get('paragraphs', 0)} 段）")
            Q["QMessageBox"].information(self.w, "匯入成功", "匯入成功")
        else:
            lp = write_import_log(f, f"result={r}", db_path=self.DB_PATH)
            Q["QMessageBox"].warning(
                self.w, "匯入失敗",
                f"匯入未完全成功（{r.get('status', 'failed')}）：\n"
                f"{r.get('error') or r}\n\n詳細記錄已寫入：\n{lp}"
            )

    def on_import_dir(self):
        Q = self._Q
        folder = Q["QFileDialog"].getExistingDirectory(self.w, "匯入資料夾")
        if not folder:
            return
        files = svc.list_importable_files(folder)
        if not files:
            Q["QMessageBox"].information(
                self.w, "匯入資料夾",
                "此資料夾第一層找不到支援的文件檔（.txt / .docx / .pptx / .pdf / .doc / .ppt）。"
            )
            return
        subj = Path(folder).name or dbmod.UNCATEGORIZED
        prog = Q["QProgressDialog"](f"準備匯入（科目：{subj}）...", "取消", 0, len(files), self.w)
        prog.setWindowTitle("匯入資料夾")
        prog.setWindowModality(Q["Qt"].WindowModal)
        prog.setMinimumDuration(0)
        ok_n, fail_n, cancelled = 0, 0, False
        last_log: Path | None = None
        for idx, fp in enumerate(files):
            if prog.wasCanceled():
                cancelled = True
                break
            prog.setLabelText(f"正在匯入 ({idx + 1}/{len(files)})：{fp.name}")
            prog.setValue(idx)
            self.app.processEvents()
            try:
                r = svc.import_file(self.con, str(fp), subj)
            except Exception as e:  # noqa: BLE001
                last_log = write_import_log(str(fp), f"exception: {e}", exc=e, db_path=self.DB_PATH)
                fail_n += 1
                continue
            if r.get("ok") and r.get("status") == "parsed":
                ok_n += 1
            else:
                last_log = write_import_log(str(fp), f"result={r}", db_path=self.DB_PATH)
                fail_n += 1
        prog.setValue(len(files))
        self.refresh_all()
        msg = f"科目：{subj}\n成功：{ok_n} 檔"
        if fail_n:
            msg += f"\n未完全成功／失敗：{fail_n} 檔\n詳細記錄：{last_log}"
        if cancelled:
            msg += "\n（已中途取消其餘檔案）"
        if fail_n:
            Q["QMessageBox"].warning(self.w, "匯入資料夾完成", msg)
        else:
            Q["QMessageBox"].information(self.w, "匯入資料夾完成", msg)

    def on_tree_context_menu(self, pos):
        it = self.tree.itemAt(pos)
        if it is None:
            return
        fid = it.data(0, self._Q["Qt"].UserRole)
        if not fid:
            return
        self.tree.setCurrentItem(it)
        fid = int(fid)
        Q = self._Q
        menu = Q["QMenu"](self.tree)
        act_rename = menu.addAction("改名（僅改顯示名稱）")
        act_move = menu.addAction("更改科目")
        act_tag = menu.addAction("全檔加標籤")
        menu.addSeparator()
        act_open = menu.addAction("開啟原檔")
        act_reveal = menu.addAction("在檔案總管中顯示")
        menu.addSeparator()
        act_reimp = menu.addAction("重新匯入此檔")
        act_export = menu.addAction("匯出此檔文字 (.txt)")
        menu.addSeparator()
        act_del = menu.addAction("刪除")
        chosen = menu.exec(self.tree.viewport().mapToGlobal(pos))
        if chosen == act_rename:
            self.on_file_rename(fid)
        elif chosen == act_move:
            self.on_file_move()
        elif chosen == act_tag:
            self.on_file_tag_all(fid)
        elif chosen == act_open:
            self.on_file_open(fid)
        elif chosen == act_reveal:
            self.on_file_reveal(fid)
        elif chosen == act_reimp:
            self.on_file_reimport(fid)
        elif chosen == act_export:
            self.on_file_export_txt(fid)
        elif chosen == act_del:
            self.on_file_del()

    def on_file_rename(self, fid: int | None = None):
        fid = fid if fid is not None else self._selected_file_id()
        if fid is None:
            return
        info = dbmod.get_file(self.con, fid)
        if not info:
            return
        Q = self._Q
        new, ok = Q["QInputDialog"].getText(
            self.w, "檔案改名", "顯示名稱（僅改 Lindex 顯示，不動硬碟原檔）:", text=info["name"]
        )
        if ok and new.strip():
            dbmod.rename_file(self.con, fid, new.strip())
            self.refresh_all()

    def on_file_tag_all(self, fid: int):
        info = dbmod.get_file(self.con, fid)
        if not info:
            return
        tag = self._prompt_tag(f"全檔加標籤 — {info['name']}")
        if tag:
            n = dbmod.add_tag_to_file(self.con, fid, tag)
            self._refresh_tags()
            self.on_search()
            self._update_status(f"已為「{info['name']}」共 {n} 段加上標籤 #{tag}")

    def _ask_yes_no(self, parent, title: str, text: str) -> bool:
        Q = self._Q
        msg = Q["QMessageBox"](parent)
        msg.setIcon(Q["QMessageBox"].Icon.Question)
        msg.setWindowTitle(title)
        msg.setText(text)
        btn_yes = msg.addButton("是", Q["QMessageBox"].ButtonRole.YesRole)
        btn_no = msg.addButton("否", Q["QMessageBox"].ButtonRole.NoRole)
        msg.setDefaultButton(btn_no)
        msg.exec()
        return msg.clickedButton() == btn_yes

    def _resolve_or_relocate_file(self, info: dict) -> Path | None:
        p = Path(info["path"])
        if p.exists():
            return p
        Q = self._Q
        if not self._ask_yes_no(
            self.w,
            "找不到原檔",
            f"找不到原檔，是否要修正原檔路徑？\n\n原路徑：{p}",
        ):
            return None
        new_path, _ = Q["QFileDialog"].getOpenFileName(
            self.w,
            "選擇新的原檔路徑",
            "",
            "支援文件 (*.docx *.pptx *.pdf *.txt *.doc *.ppt);;所有檔案 (*.*)",
        )
        if not new_path:
            return None
        try:
            dbmod.update_file_path(self.con, info["id"], new_path)
        except ValueError as e:
            Q["QMessageBox"].warning(self.w, "修正原檔路徑失敗", str(e))
            return None
        self._refresh_tree()
        self._update_status(f"已修正原檔路徑：{new_path}")
        return Path(new_path)

    def on_file_open(self, fid: int):
        info = dbmod.get_file(self.con, fid)
        if not info:
            return
        p = self._resolve_or_relocate_file(info)
        if not p:
            return
        Q = self._Q
        try:
            os.startfile(str(p))
        except Exception as e:  # noqa: BLE001
            Q["QMessageBox"].warning(self.w, "開啟失敗", str(e))

    def on_file_reveal(self, fid: int):
        info = dbmod.get_file(self.con, fid)
        if not info:
            return
        p = self._resolve_or_relocate_file(info)
        if not p:
            return
        Q = self._Q
        import subprocess
        try:
            subprocess.Popen(["explorer", f"/select,{p}"])
        except Exception as e:  # noqa: BLE001
            Q["QMessageBox"].warning(self.w, "開啟資料夾失敗", str(e))

    def on_file_reimport(self, fid: int):
        info = dbmod.get_file(self.con, fid)
        if not info:
            return
        p = self._resolve_or_relocate_file(info)
        if not p:
            return
        Q = self._Q
        ok = Q["QMessageBox"].question(
            self.w, "重新匯入",
            f"重新匯入「{info['name']}」？\n這會覆蓋此檔在 Lindex 內現有的段落與編輯。"
        )
        if ok != Q["QMessageBox"].StandardButton.Yes:
            return
        try:
            r = self._run_busy(
                f"正在重新匯入：{info['name']}…",
                lambda: svc.import_file(self.con, str(p), info["subject"]),
            )
        except Exception as e:  # noqa: BLE001
            lp = write_import_log(str(p), f"exception: {e}", exc=e, db_path=self.DB_PATH)
            self._update_status(f"重新匯入失敗：{info['name']}")
            Q["QMessageBox"].critical(self.w, "重新匯入失敗", f"失敗：{e}\n\n詳細記錄：\n{lp}")
            return
        self.refresh_all()
        if r.get("ok") and r.get("status") == "parsed":
            self._update_status(f"已重新匯入：{info['name']}（{r.get('paragraphs', 0)} 段）")
            Q["QMessageBox"].information(self.w, "重新匯入成功", f"已重新匯入，共 {r.get('paragraphs', 0)} 段")
        else:
            lp = write_import_log(str(p), f"result={r}", db_path=self.DB_PATH)
            Q["QMessageBox"].warning(
                self.w, "重新匯入未完全成功",
                f"狀態：{r.get('status', 'failed')}\n{r.get('error') or r}\n\n詳細記錄：\n{lp}"
            )

    def on_file_export_txt(self, fid: int):
        info = dbmod.get_file(self.con, fid)
        if not info:
            return
        Q = self._Q
        stem = Path(info["name"]).stem or "export"
        out_path, _ = Q["QFileDialog"].getSaveFileName(
            self.w, "匯出此檔文字", f"{stem}.txt", "純文字 (*.txt)"
        )
        if not out_path:
            return
        paras = dbmod.get_file_paragraphs(self.con, fid)
        content = "\n\n".join(p["text"].strip() for p in paras if (p["text"] or "").strip())
        try:
            Path(out_path).write_text(content + ("\n" if content else ""), encoding="utf-8")
            Q["QMessageBox"].information(self.w, "匯出成功", f"已匯出 {len(paras)} 段至：\n{out_path}")
        except Exception as e:  # noqa: BLE001
            Q["QMessageBox"].critical(self.w, "匯出失敗", str(e))

    def on_file_move(self):
        fid = self._selected_file_id()
        if fid is None:
            return
        subj = self._ask_subject("改檔科目")
        if subj:
            dbmod.update_file_subject(self.con, fid, subj)
            self.refresh_all()

    def on_file_del(self):
        fid = self._selected_file_id()
        if fid is None:
            return
        Q = self._Q
        info = dbmod.get_file(self.con, fid)
        ok = Q["QMessageBox"].question(self.w, "刪檔",
                                      f"刪除「{info['name']}」？連段落一起刪。")
        if ok == Q["QMessageBox"].StandardButton.Yes:
            dbmod.delete_file(self.con, fid)
            self.refresh_all()

    def on_tag_manage(self):
        Q = self._Q
        dlg = Q["QDialog"](self.w)
        dlg.setWindowTitle("標籤管理（僅刪除）")
        if find_icon():
            from PySide6.QtGui import QIcon as _I
            dlg.setWindowIcon(_I(find_icon()))
        lay = Q["QVBoxLayout"](dlg)
        lst = Q["QListWidget"](dlg)
        for t in dbmod.list_all_tags(self.con):
            lst.addItem(f"{t['name']} ({t['count']})")
        lay.addWidget(lst)
        btns = Q["QDialogButtonBox"](Q["QDialogButtonBox"].Close, dlg)
        btn_del = self._Q["QPushButton"]("刪除所選標籤")
        btns.addButton(btn_del, Q["QDialogButtonBox"].ActionRole)
        lay.addWidget(btns)

        def _del():
            it = lst.currentItem()
            if not it:
                return
            name = it.text().split(" (")[0]
            dbmod.delete_tag(self.con, name)
            lst.clear()
            for t in dbmod.list_all_tags(self.con):
                lst.addItem(f"{t['name']} ({t['count']})")
            self._refresh_tags()
            self.on_search()
        btn_del.clicked.connect(_del)
        btns.rejected.connect(dlg.reject)
        dlg.exec()

    # ---------- settings ----------
    def on_settings(self):
        Q = self._Q
        dlg = Q["QDialog"](self.w)
        dlg.setWindowTitle("設定 — 專有名詞 / 備份與還原")
        dlg.resize(560, 540)
        if find_icon():
            from PySide6.QtGui import QIcon as _I
            dlg.setWindowIcon(_I(find_icon()))
        lay = Q["QVBoxLayout"](dlg)
        lay.setSpacing(10)

        # ---- 區塊 1: 專有名詞詞庫 ----
        grp_dict = Q["QGroupBox"]("專有名詞詞庫")
        dict_lay = Q["QVBoxLayout"](grp_dict)
        dict_lay.addWidget(Q["QLabel"]("存放於 %AppData%\\Lindex\\domain_dict.user.txt"))
        lbl_fmt = Q["QLabel"]("格式：每行一詞；或 錯→正 / 錯->正 / 錯=正 做明確替換；新增後下次匯入生效")
        lbl_fmt.setStyleSheet("color:#667085;")
        dict_lay.addWidget(lbl_fmt)
        lst = Q["QListWidget"](dlg)
        for ln in dictfix.get_user_lines():
            lst.addItem(ln)
        dict_lay.addWidget(lst, 1)
        row = Q["QHBoxLayout"]()
        le = Q["QLineEdit"]()
        le.setClearButtonEnabled(True)
        le.setPlaceholderText("新增：詞語 或 錯→正")
        btn_add = Q["QPushButton"]("新增")
        btn_rm = Q["QPushButton"]("刪除所選")
        btn_rm.setProperty("role", "danger")
        row.addWidget(le, 1)
        row.addWidget(btn_add)
        row.addWidget(btn_rm)
        dict_lay.addLayout(row)
        btn_recorrect = Q["QPushButton"]("重新校正未手改段落")
        dict_lay.addWidget(btn_recorrect)
        lay.addWidget(grp_dict, 1)

        # ---- 區塊 2: 資料庫備份與還原 ----
        grp_db = Q["QGroupBox"]("資料庫備份與還原")
        db_lay = Q["QVBoxLayout"](grp_db)
        lbl_db = Q["QLabel"]("安全備份會在程式開啟中輸出完整一致的 .db 檔；一鍵還原會覆蓋目前全部資料。")
        lbl_db.setWordWrap(True)
        lbl_db.setStyleSheet("color:#667085;")
        db_lay.addWidget(lbl_db)
        row2 = Q["QHBoxLayout"]()
        btn_backup = Q["QPushButton"]("安全備份 (DB)")
        btn_backup.setProperty("role", "primary")
        btn_restore = Q["QPushButton"]("一鍵還原 (DB)")
        btn_restore.setProperty("role", "danger")
        row2.addWidget(btn_backup)
        row2.addWidget(btn_restore)
        db_lay.addLayout(row2)
        lay.addWidget(grp_db)

        try:
            from lindex import legacy
            hf = legacy.detect_high_fidelity()
            info = Q["QLabel"](f"高保真通道：Word={'有' if hf.get('word') else '無'} /"
                               f" LibreOffice={'有' if hf.get('libreoffice') else '無'}"
                               "（老 doc/ppt 複雜排版請另存 docx/pptx）")
        except Exception:
            info = Q["QLabel"]("高保真通道：未知")
        info.setStyleSheet("color:#667085;")
        lay.addWidget(info)
        btns = Q["QDialogButtonBox"](Q["QDialogButtonBox"].Close, dlg)
        lay.addWidget(btns)
        btns.rejected.connect(dlg.reject)

        def _save_lines():
            dictfix.save_user_lines([lst.item(i).text() for i in range(lst.count())])

        def _add():
            t = le.text().strip()
            if t:
                lst.addItem(t)
                le.clear()
                _save_lines()
        def _rm():
            for it in lst.selectedItems():
                lst.takeItem(lst.row(it))
            _save_lines()
        def _recorrect():
            n = self._run_busy("正在重新校正未手改段落…", lambda: svc.recorrect_paragraphs(self.con))
            self._update_status(f"已完成重新校正（{n} 段）")
            Q["QMessageBox"].information(dlg, "重新校正", f"已校正 {n} 段（手改段落略過）")
            self.on_search()
        def _backup():
            p, _ = Q["QFileDialog"].getSaveFileName(dlg, "安全備份", "lindex-backup.db", "SQLite (*.db)")
            if p:
                try:
                    self.backup_database(p)
                    Q["QMessageBox"].information(dlg, "安全備份", f"已完成安全備份：\n{p}")
                except Exception as e:  # noqa: BLE001
                    Q["QMessageBox"].critical(dlg, "備份失敗", str(e))

        def _restore():
            p, _ = Q["QFileDialog"].getOpenFileName(
                dlg, "選擇要還原的備份檔", "", "SQLite (*.db);;所有檔案 (*.*)"
            )
            if not p:
                return
            try:
                dbmod.validate_backup_db(p)
            except Exception as e:  # noqa: BLE001
                Q["QMessageBox"].critical(dlg, "備份檔無效", str(e))
                return
            if not self._ask_yes_no(
                dlg,
                "確認一鍵還原",
                f"還原備份會覆蓋目前 Lindex 內的全部資料（建議先執行「安全備份」）。\n\n備份檔：{p}\n\n確定要還原嗎？",
            ):
                return
            try:
                self.restore_database(p)
                Q["QMessageBox"].information(dlg, "一鍵還原", f"已完成還原：\n{p}")
            except Exception as e:  # noqa: BLE001
                Q["QMessageBox"].critical(dlg, "還原失敗", str(e))

        btn_add.clicked.connect(_add)
        le.returnPressed.connect(_add)
        btn_rm.clicked.connect(_rm)
        btn_recorrect.clicked.connect(_recorrect)
        btn_backup.clicked.connect(_backup)
        btn_restore.clicked.connect(_restore)
        dlg.exec()

    def backup_database(self, dest_path: str | Path) -> Path:
        out = dbmod.backup_db(self.con, dest_path)
        self._update_status(f"已完成安全備份：{out}")
        return out

    def restore_database(self, src_path: str | Path) -> None:
        dbmod.validate_backup_db(src_path)
        self.con.close()
        try:
            dbmod.restore_db(src_path, self.DB_PATH)
        finally:
            self.con = dbmod.connect(self.DB_PATH)
        self._undo.clear()
        self._rows.clear()
        self.refresh_all()
        self._update_status(f"已從備份還原：{src_path}")

    def run(self):
        self.w.show()
        raise SystemExit(self.app.exec())


def main():
    MainWindow().run()


if __name__ == "__main__":
    main()
