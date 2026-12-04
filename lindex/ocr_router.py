"""OCR router: scanned PDF pages -> color-ink cleanup, layout routing, logical paragraphs.

- vertical scanned pages (直書):
    WensuPaperResume local_ocr pipeline — color ink cleanup, blank-page skip,
    vertical ink projection column splitting, margin filtering, vertical dash
    (——) detection, 90° CCW rotation -> PP-OCRv5 rec (CPU, ~16MB), geometric
    paragraph reconstruction with standard searchable Unicode (no PUA).
- horizontal scanned pages (橫排):
    color ink cleanup, blank-page skip -> PP-OCRv5 det+rec, reading-order sort,
    geometric paragraph grouping.
- Tesseract chi_tra_vert kept as last-resort fallback.
"""
from __future__ import annotations

import ctypes
import os
import queue
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import numpy as np

# ── Standard Chinese numbering & OCR cleanup (searchable Unicode, no PUA) ────
CN_NUMS = [
    "一", "二", "三", "四", "五", "六", "七", "八", "九", "十",
    "十一", "十二", "十三", "十四", "十五", "十六", "十七", "十八", "十九", "二十",
    "二十一", "二十二", "二十三", "二十四", "二十五", "二十六", "二十七", "二十八", "二十九", "三十",
    "三十一", "三十二", "三十三", "三十四", "三十五", "三十六", "三十七", "三十八", "三十九", "四十",
]
CN_TO_IDX = {s: i for i, s in enumerate(CN_NUMS)}

_KEEP_TRAD = set("才念了后里台面干只发閆闫范丑云游咸")

_PUNCT_NORM = str.maketrans({
    "﹁": "「", "﹂": "」",
    "﹃": "『", "﹄": "』",
    "︵": "（", "︶": "）",
    "(": "（", ")": "）",
    "︽": "《", "︾": "》",
    "︿": "〈", "﹀": "〉",
    "︻": "【", "︼": "】",
    "·": "‧", "・": "‧", "﹒": "‧",
    ":": "：", ";": "；", ",": "，", "?": "？", "!": "！",
})

_SPEAKER_FIX = (
    (re.compile(r"(師尊老大人|院長大人|活佛老師|濟公活佛|南海古佛|關聖帝君|月慧菩薩|仙佛|象)日([：:])"), r"\1曰："),
    (re.compile(r"^([壹貳參肆伍陸柒捌玖拾])([^、])"), r"\1、\2"),
    (re.compile(r"([EA])O[‧：:]"), r"\1Q："),
)

_COMMON_TYPOS = (
    ("己經", "已經"),
    ("訓誠", "訓誡"),
    ("規誠", "規誡"),
    ("孑要", "不要"),
)

SPEAKER_HEAD = re.compile(r"^(?:[\u4e00-\u9fff]{2,6}(?:曰|慈示|慈悲)|象曰)[：:]")
BIG_H1_RE = re.compile(r"^[壹貳參肆伍陸柒捌玖拾]、")
SMALL_H1_RE = re.compile(r"^([一二三四五六七八九十]+)、?")
PAREN_H2_RE = re.compile(r"^[（(]([一二三四五六七八九十]+)[）)]")
NUM_ITEM_RE = re.compile(r"^(\d{1,3})[.．、]?")

_S2T = None
_REC_ENGINE = None
_FULL_ENGINE = None


def _get_s2t():
    global _S2T
    if _S2T is None:
        try:
            from opencc import OpenCC
            _S2T = OpenCC("s2t")
        except Exception:
            try:
                from opencc.opencc import OpenCC
                _S2T = OpenCC("s2t")
            except Exception:
                _S2T = False
    return _S2T or None


def _avail_ram_gb() -> float | None:
    """Return available physical RAM in GB on Windows (<1ms), or None if unavailable."""
    if os.name != "nt":
        return None
    try:
        class _MEMSTAT(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]
        st = _MEMSTAT()
        st.dwLength = ctypes.sizeof(_MEMSTAT)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
            return st.ullAvailPhys / (1024 ** 3)
    except Exception:
        pass
    return None


def choose_ocr_workers(
    n_pages: int,
    cpu_count: int | None = None,
    avail_ram_gb: float | None = None,
) -> tuple[int, int]:
    """Auto-decide (workers, onnx_intra_threads) for multi-page OCR.

    Returns (1, 0) for single-page jobs or low-spec machines (0 = ONNX default).
    Leaves CPU/RAM headroom so the desktop stays responsive.
    """
    cpus = cpu_count if cpu_count is not None else (os.cpu_count() or 1)
    if n_pages <= 1 or cpus < 4:
        return (1, 0)
    cpu_cap = 2 if cpus <= 4 else min(4, max(1, (cpus - 1) // 2))
    ram = _avail_ram_gb() if avail_ram_gb is None else avail_ram_gb
    ram_cap = max(1, int((ram - 1.0) // 0.8)) if ram is not None else cpu_cap
    workers = min(n_pages, cpu_cap, ram_cap)
    if workers <= 1:
        return (1, 0)
    intra = max(1, max(cpus - 2, workers) // workers)
    return (workers, intra)


def _create_rec_engine(intra_threads: int = 0):
    from rapidocr import EngineType, LangRec, ModelType, OCRVersion, RapidOCR
    params = {
        "Global.use_det": False,
        "Global.use_cls": False,
        "Global.use_rec": True,
        "Rec.engine_type": EngineType.ONNXRUNTIME,
        "Rec.lang_type": LangRec.CH,
        "Rec.model_type": ModelType.MOBILE,
        "Rec.ocr_version": OCRVersion.PPOCRV5,
    }
    if intra_threads > 0:
        params["EngineConfig.onnxruntime.intra_op_num_threads"] = intra_threads
        params["EngineConfig.onnxruntime.inter_op_num_threads"] = 1
    return RapidOCR(params=params)


def _create_full_engine(intra_threads: int = 0):
    try:
        from rapidocr import EngineType, LangDet, LangRec, ModelType, OCRVersion, RapidOCR
        params = {
            "Global.use_det": True,
            "Global.use_cls": False,  # v2 cls falsely flips ~20% of horizontal Traditional Chinese lines 180 deg
            "Global.use_rec": True,
            "Det.engine_type": EngineType.ONNXRUNTIME,
            "Det.lang_type": LangDet.CH,
            "Det.model_type": ModelType.MOBILE,
            "Det.ocr_version": OCRVersion.PPOCRV5,
            "Rec.engine_type": EngineType.ONNXRUNTIME,
            "Rec.lang_type": LangRec.CH,
            "Rec.model_type": ModelType.MOBILE,
            "Rec.ocr_version": OCRVersion.PPOCRV5,
        }
        if intra_threads > 0:
            params["EngineConfig.onnxruntime.intra_op_num_threads"] = intra_threads
            params["EngineConfig.onnxruntime.inter_op_num_threads"] = 1
        return ("rapidocr", RapidOCR(params=params))
    except Exception:
        from rapidocr_onnxruntime import RapidOCR
        return ("legacy", RapidOCR())


def _get_rec_engine():
    """Cached PP-OCRv5 rec-only engine (~16MB, CPU)."""
    global _REC_ENGINE
    if _REC_ENGINE is None:
        _REC_ENGINE = _create_rec_engine(0)
    return _REC_ENGINE


def _get_full_engine():
    """Cached PP-OCRv5 det+rec engine for horizontal scanned pages."""
    global _FULL_ENGINE
    if _FULL_ENGINE is None:
        _FULL_ENGINE = _create_full_engine(0)
    return _FULL_ENGINE


def _base_dir() -> Path:
    import sys
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return Path(__file__).resolve().parent.parent


def _find_tess_exe() -> str:
    import sys
    cands = [
        _base_dir() / "tesseract" / "tesseract.exe",
        Path(sys.prefix) / "tesseract" / "tesseract.exe",
        Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"),
    ]
    env = os.environ.get("Lindex_TESS_EXE")
    if env:
        cands.insert(0, Path(env))
    for c in cands:
        if Path(c).exists():
            return str(c)
    return r"C:\Program Files\Tesseract-OCR\tesseract.exe"


def _find_tessdata() -> str:
    import sys
    cands = [
        _base_dir() / "tessdata",
        _base_dir() / "assets" / "tessdata",
        Path(sys.prefix) / "tessdata",
    ]
    env = os.environ.get("Lindex_TESSDATA")
    if env:
        cands.insert(0, Path(env))
    for c in cands:
        if Path(c).is_dir() and list(Path(c).glob("*.traineddata")):
            return str(c)
    return r"C:\Users\user\AppData\Local\Temp\opencode\tessdata"


TESS_EXE = _find_tess_exe()
TESSDATA = _find_tessdata()


def render_page(pdf_path: str | Path, page_no: int, dpi: int = 300) -> str:
    import pymupdf
    doc = pymupdf.open(str(pdf_path))
    pix = doc[page_no - 1].get_pixmap(dpi=dpi)
    out = os.path.join(os.environ.get("TEMP", "."), f"lindex_p{page_no}.png")
    pix.save(out)
    return out


def _render_rgb(doc, page_no: int, dpi: int = 200) -> np.ndarray:
    pm = doc[page_no - 1].get_pixmap(dpi=dpi)
    return np.frombuffer(pm.samples, dtype=np.uint8).reshape(pm.height, pm.width, pm.n)[:, :, :3].copy()


# ── Reading-order utilities (kept for tests & horizontal OCR) ────────────────
def _box_stats(box: list) -> tuple[float, float, float, float]:
    xs = [p[0] for p in box]
    ys = [p[1] for p in box]
    w, h = max(xs) - min(xs), max(ys) - min(ys)
    return (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2, w, h


def _median(values: list[float]) -> float:
    s = sorted(values)
    return s[len(s) // 2] if s else 0.0


def sort_reading_order(boxes: list[list]) -> list[int]:
    """Return box indices in reading order (Umi-OCR style, no models).

    - vertical (median h/w > 1.5): columns right->left, inside top->bottom
    - horizontal: rows top->bottom, inside left->right
    """
    n = len(boxes)
    if n <= 1:
        return list(range(n))
    stats = [_box_stats(b) for b in boxes]
    aspects = [h / w for _, _, w, h in stats if w > 0]
    vertical = _median(aspects) > 1.5 if aspects else False
    if vertical:
        widths = [w for _, _, w, _ in stats]
        thr = max(_median(widths) * 0.8, 5.0)
        order = sorted(range(n), key=lambda i: -stats[i][0])
        cols: list[list[int]] = []
        for i in order:
            placed = False
            for col in cols:
                if abs(stats[i][0] - stats[col[0]][0]) <= thr:
                    col.append(i)
                    placed = True
                    break
            if not placed:
                cols.append([i])
        out = []
        for col in cols:
            col.sort(key=lambda i: stats[i][1])
            out.extend(col)
        return out
    heights = [h for _, _, _, h in stats]
    thr = max(_median(heights) * 0.6, 4.0)
    order = sorted(range(n), key=lambda i: stats[i][1])
    rows: list[list[int]] = []
    for i in order:
        placed = False
        for row in rows:
            if abs(stats[i][1] - stats[row[0]][1]) <= thr:
                row.append(i)
                placed = True
                break
        if not placed:
            rows.append([i])
    out = []
    for row in rows:
        row.sort(key=lambda i: stats[i][0])
        out.extend(row)
    return out


def order_ocr_result(res: list | None, img: str,
                     ignore_regions: list[tuple[float, float, float, float]] | None = None
                     ) -> list[tuple[str, float]]:
    if not res:
        return []
    items = list(res)
    if ignore_regions:
        try:
            from PIL import Image
            W, H = Image.open(img).size
        except Exception:
            W = H = 0
        kept = []
        for box, txt, conf in items:
            cx, cy = _box_stats(box)[0], _box_stats(box)[1]
            drop = False
            for x0, y0, x1, y1 in ignore_regions:
                if W and H and x0 * W <= cx <= x1 * W and y0 * H <= cy <= y1 * H:
                    drop = True
                    break
            if not drop:
                kept.append((box, txt, conf))
        items = kept
    order = sort_reading_order([b for b, _, _ in items])
    return [(items[i][1], items[i][2]) for i in order]


def rapid_ocr_lines(img: str,
                    ignore_regions: list[tuple[float, float, float, float]] | None = None
                    ) -> list[tuple[str, float]]:
    from rapidocr_onnxruntime import RapidOCR
    res, _ = RapidOCR()(img)
    return order_ocr_result(res, img, ignore_regions)


# ── WensuPaperResume local_ocr core (adapted for Lindex standard Unicode) ───
@dataclass
class ColSeg:
    x0: int
    x1: int
    y0: int
    y1: int
    text: str
    score: float
    is_margin: bool = False


def clean_color_ink(rgb: np.ndarray) -> np.ndarray:
    """Erase blue/red handwritten notes (high chroma, non-black) while keeping dark print."""
    r = rgb[:, :, 0].astype(np.int16)
    g = rgb[:, :, 1].astype(np.int16)
    b = rgb[:, :, 2].astype(np.int16)
    chroma = np.maximum(np.maximum(r, g), b) - np.minimum(np.minimum(r, g), b)
    is_color = (chroma > 24) & (np.minimum(np.minimum(r, g), b) > 35)
    out = rgb.copy()
    out[is_color] = 255
    return out


def _find_runs(mask: np.ndarray, min_len: int, merge_gap: int = 0) -> list[tuple[int, int]]:
    runs: list[tuple[int, int]] = []
    s = None
    for i, v in enumerate(mask):
        if v and s is None:
            s = i
        elif not v and s is not None:
            if i - s >= min_len:
                if runs and s - runs[-1][1] <= merge_gap:
                    runs[-1] = (runs[-1][0], i)
                else:
                    runs.append((s, i))
            s = None
    if s is not None and len(mask) - s >= min_len:
        if runs and s - runs[-1][1] <= merge_gap:
            runs[-1] = (runs[-1][0], len(mask))
        else:
            runs.append((s, len(mask)))
    return runs


def is_blank_page(rgb: np.ndarray) -> bool:
    h, w = rgb.shape[:2]
    dark = rgb.mean(axis=2) < 195
    inner = dark[int(h * 0.06):int(h * 0.94), int(w * 0.05):int(w * 0.95)]
    return int(inner.sum()) < 400


def detect_vertical_by_projection(rgb: np.ndarray) -> bool:
    """Fast ink-projection layout classifier: True if page is vertical columns (直書).

    Vertical pages have >=4 narrow column bands separated by vertical whitespace
    (most x_runs are narrow single-character columns); horizontal pages have 1-2
    wide text blocks so x_narrow is 0-2.
    """
    h, w = rgb.shape[:2]
    dark = rgb.mean(axis=2) < 195
    inner = dark[int(h * 0.06):int(h * 0.94), int(w * 0.05):int(w * 0.95)]
    if int(inner.sum()) < 400:
        return False
    proj_x = inner.sum(axis=0)
    x_runs = _find_runs(proj_x > 8, min_len=10, merge_gap=4)
    if not x_runs:
        return False
    col_max_w = max(90, int(w * 0.08))
    x_narrow = [b - a for a, b in x_runs if 10 <= b - a <= col_max_w]
    if len(x_narrow) >= 4 and len(x_narrow) >= len(x_runs) * 0.7:
        return True
    proj_y = inner.sum(axis=1)
    y_runs = _find_runs(proj_y > 8, min_len=10, merge_gap=4)
    y_narrow = [b - a for a, b in y_runs if 10 <= b - a <= max(90, int(h * 0.08))]
    return len(x_narrow) >= 2 and len(x_narrow) > len(y_narrow) * 1.4


def _detect_dash_splits(col_dark: np.ndarray, col_w: int) -> list[tuple[int, int]]:
    """Detect vertical em-dash (——) inside a column crop."""
    row_cnt = col_dark.sum(axis=1)
    thin_max = max(8, int(col_w * 0.36))
    is_thin = (row_cnt >= 1) & (row_cnt <= thin_max)
    dashes: list[tuple[int, int]] = []
    for y0, y1 in _find_runs(is_thin, min_len=int(col_w * 0.50), merge_gap=9):
        if y1 - y0 < int(col_w * 1.40):
            continue
        sub = col_dark[y0:y1, :]
        xs_per_row = [np.where(r)[0] for r in sub if r.any()]
        if len(xs_per_row) < col_w * 1.1:
            continue
        p90_stroke = float(np.percentile([x[-1] - x[0] + 1 for x in xs_per_row], 90))
        med_cx = float(np.median([(x[0] + x[-1]) / 2 for x in xs_per_row]))
        if p90_stroke <= max(6, col_w * 0.22) and abs(med_cx - col_w / 2) <= col_w * 0.30:
            dashes.append((y0, y1))
    return dashes


def _rec_crop(rec, rgb: np.ndarray, x0: int, x1: int, y0: int, y1: int) -> tuple[str, float]:
    h, w = rgb.shape[:2]
    pad_x, pad_y = 6, 6
    crop = rgb[max(0, y0 - pad_y):min(h, y1 + pad_y), max(0, x0 - pad_x):min(w, x1 + pad_x)]
    if crop.size == 0 or crop.shape[0] < 10 or crop.shape[1] < 6:
        return "", 0.0
    rot = np.ascontiguousarray(np.rot90(crop, 1))
    res = rec(rot)
    if getattr(res, "txts", None):
        return res.txts[0].strip(), float(res.scores[0])
    return "", 0.0


def ocr_page_columns(rgb_clean: np.ndarray, rec) -> list[ColSeg]:
    h, w = rgb_clean.shape[:2]
    dark = rgb_clean.mean(axis=2) < 195
    if is_blank_page(rgb_clean):
        return []

    proj_x = dark[int(h * 0.04):int(h * 0.96), :].sum(axis=0)
    col_runs = _find_runs(proj_x > 8, min_len=12, merge_gap=4)
    if not col_runs:
        return []

    med_w = float(np.median([x1 - x0 for x0, x1 in col_runs]))
    segs: list[ColSeg] = []
    for x0, x1 in reversed(col_runs):  # vertical Chinese: right -> left
        cw = x1 - x0
        xc = (x0 + x1) / 2
        is_margin = (xc < w * 0.13 or xc > w * 0.89) and cw < med_w * 0.82

        col_dark = dark[:, x0:x1]
        proj_y = col_dark.sum(axis=1)
        y_runs = _find_runs(proj_y >= 2, min_len=8, merge_gap=int(cw * 2.8))
        y_runs = [(y0, y1) for y0, y1 in y_runs if (y1 - y0) >= max(10, int(cw * 0.55))]

        for y0, y1 in y_runs:
            if is_margin:
                txt, sc = _rec_crop(rec, rgb_clean, x0, x1, y0, y1)
                if txt:
                    segs.append(ColSeg(x0, x1, y0, y1, txt, sc, is_margin=True))
                continue

            sub_dark = col_dark[y0:y1, :]
            dashes = _detect_dash_splits(sub_dark, cw)
            if dashes:
                parts: list[str] = []
                scores: list[float] = []
                cur = y0
                for dy0, dy1 in dashes:
                    if y0 + dy0 - cur > cw * 0.6:
                        t, s = _rec_crop(rec, rgb_clean, x0, x1, cur, y0 + dy0)
                        if t:
                            parts.append(t)
                            scores.append(s)
                    parts.append("——")
                    cur = y0 + dy1
                if y1 - cur > cw * 0.6:
                    t, s = _rec_crop(rec, rgb_clean, x0, x1, cur, y1)
                    if t:
                        parts.append(t)
                        scores.append(s)
                txt = "".join(parts)
                sc = float(np.mean(scores)) if scores else 0.0
            else:
                txt, sc = _rec_crop(rec, rgb_clean, x0, x1, y0, y1)

            if txt:
                segs.append(ColSeg(x0, x1, y0, y1, txt, sc, is_margin=False))
    return segs


def clean_ocr_text(t: str) -> str:
    """Traditional Chinese cleanup with _KEEP_TRAD whitelist + standard horizontal punctuation."""
    s2t = _get_s2t()
    if s2t is not None:
        t = "".join(c if c in _KEEP_TRAD else s2t.convert(c) for c in t)
    t = t.translate(_PUNCT_NORM)
    for pat, rep in _SPEAKER_FIX:
        t = pat.sub(rep, t)
    for bad, good in _COMMON_TYPOS:
        t = t.replace(bad, good)
    # Repair vertical left corner bracket 「 misread as 一 when closing 」 is unmatched
    if t.count("「") < t.count("」"):
        t = re.sub(r"([叫做為稱說曰是：:])一([^「」\n]{1,20})」", r"\1「\2」", t)
    t = re.sub(r"[oO0]$", "。", t)
    return t


def _normalize_heading_prefix(text: str, *, level: str, seq_h1: list[int], seq_h2: list[int]) -> str:
    """Repair OCR-mangled single-width heading numbers into standard searchable Unicode."""
    if level == "small_h1":
        m = SMALL_H1_RE.match(text)
        if m and m.group(1) in CN_TO_IDX:
            idx = CN_TO_IDX[m.group(1)]
            rest = text[m.end():]
            if "、" in text[:len(m.group(1)) + 1] or "——" in text[:14] or idx in (seq_h1[0], seq_h1[0] + 1):
                if idx < seq_h1[0] and "——" in text[:14]:
                    idx = seq_h1[0]
                seq_h1[0] = idx + 1
                seq_h2[0] = 0
                return f"{CN_NUMS[idx]}、{rest}"
    elif level == "paren_h2":
        m = PAREN_H2_RE.match(text)
        if m and m.group(1) in CN_TO_IDX:
            idx = CN_TO_IDX[m.group(1)]
            seq_h2[0] = idx + 1
            return f"（{CN_NUMS[idx]}）{text[m.end():]}"
        if re.match(r"^[一二三四五六七八九十下丁工闫閆口T](?=[\u4e00-\u9fffA-Za-z])", text):
            idx = seq_h2[0]
            seq_h2[0] += 1
            if idx < len(CN_NUMS):
                return f"（{CN_NUMS[idx]}）{text[1:]}"
        idx = seq_h2[0]
        seq_h2[0] += 1
        if idx < len(CN_NUMS):
            return f"（{CN_NUMS[idx]}）{text}"
    elif level == "num_item":
        m = NUM_ITEM_RE.match(text)
        if m:
            n = int(m.group(1))
            if 1 <= n <= 100:
                return f"{n}.{text[m.end():]}"
    return text


def reconstruct_vertical_paragraphs(
    segs: list[ColSeg],
    page_w: int,
    page_h: int,
    *,
    is_first_page: bool = False,
    has_big_h1: bool = False,
    seq_h1: list[int] | None = None,
    seq_h2: list[int] | None = None,
) -> list[str]:
    """Reconstruct logical paragraphs from vertical column segments (standard Unicode)."""
    body_segs = [s for s in segs if not s.is_margin]
    if not body_segs:
        return []
    if seq_h1 is None:
        seq_h1 = [0]
    if seq_h2 is None:
        seq_h2 = [0]

    med_w = float(np.median([s.x1 - s.x0 for s in body_segs]))
    top_ys = sorted(s.y0 for s in body_segs if s.y0 < page_h * 0.45)
    base_top = top_ys[0] if top_ys else int(page_h * 0.1)
    bot_ys = sorted(s.y1 for s in body_segs if s.y1 > page_h * 0.75)
    base_bot = int(np.percentile(bot_ys, 85)) if bot_ys else int(page_h * 0.88)

    paras: list[dict] = []
    last_h2_y0: int | None = None

    for s in body_segs:
        txt = clean_ocr_text(s.text)
        if not txt:
            continue

        # Same-column bottom segment (e.g. right-aligned date + venue)
        if paras and abs(s.x0 - paras[-1]["x0"]) < med_w * 0.6 and s.y0 > page_h * 0.55:
            gap = s.y0 - paras[-1]["y1"]
            sep = "　" if gap > med_w * 0.6 else ""
            paras[-1]["text"] += sep + txt
            paras[-1]["y1"] = s.y1
            continue

        is_date = is_first_page and len(paras) == 1 and s.y0 > page_h * 0.55
        is_num_item = bool(NUM_ITEM_RE.match(txt)) and (s.y0 - base_top > med_w * 2.0)
        same_h2_indent = last_h2_y0 is not None and abs(s.y0 - last_h2_y0) <= med_w * 0.45
        is_paren_h2 = (
            bool(PAREN_H2_RE.match(txt))
            or (
                not SPEAKER_HEAD.match(txt)
                and not BIG_H1_RE.match(txt)
                and (
                    (
                        (med_w * 0.35 <= s.y0 - base_top <= med_w * 3.8)
                        and ("：" in txt[:8] or txt[1:3] in ("EQ", "AQ") or (same_h2_indent and len(txt) <= 5))
                        and bool(re.match(r"^[一二三四五六七八九十下丁工闫閆口T]", txt))
                    )
                    or (same_h2_indent and "：" in txt[:6])
                )
            )
        )
        is_speaker = bool(SPEAKER_HEAD.match(txt))
        is_big_h1 = bool(BIG_H1_RE.match(txt))
        is_small_h1_cand = bool(SMALL_H1_RE.match(txt)) and (
            "、" in txt[:3] or "——" in txt[:14] or (has_big_h1 and s.y0 - base_top <= med_w * 2.0)
        )

        is_cont = False
        if paras and not (is_date or is_num_item or is_paren_h2 or is_speaker or is_big_h1 or is_small_h1_cand):
            prev = paras[-1]
            if prev["is_q"]:
                if s.y0 - prev["start_y0"] >= med_w * 3.0 and s.y0 < page_h * 0.5:
                    is_cont = True
                elif abs(s.y0 - prev["last_y0"]) <= med_w * 0.7 and s.y0 - base_top >= med_w * 3.0:
                    is_cont = True
            else:
                if not prev["is_title_or_date"]:
                    if s.y0 - prev["start_y0"] >= med_w * 2.5 and s.y0 < page_h * 0.5:
                        is_cont = True
                    elif prev["y1"] >= base_bot - med_w * 3.0:
                        if s.y0 - prev["start_y0"] >= med_w * 0.6 and s.y0 < page_h * 0.5:
                            is_cont = True
                        elif prev["start_y0"] - base_top >= med_w * 1.5 and s.y0 - base_top <= med_w * 0.8:
                            is_cont = True

        if is_cont:
            prev = paras[-1]
            if prev["is_q"] and (base_bot - prev["y1"] > med_w * 1.8):
                prev["text"] += "\n" + txt
            else:
                prev["text"] += txt
            prev["y1"] = s.y1
            prev["last_y0"] = s.y0
            continue

        if is_big_h1:
            seq_h1[0] = 0
            seq_h2[0] = 0
        elif is_num_item:
            txt = _normalize_heading_prefix(txt, level="num_item", seq_h1=seq_h1, seq_h2=seq_h2)
        elif is_paren_h2:
            txt = _normalize_heading_prefix(txt, level="paren_h2", seq_h1=seq_h1, seq_h2=seq_h2)
            last_h2_y0 = s.y0
        elif not (is_first_page and not paras) and not is_speaker and not is_date:
            txt = _normalize_heading_prefix(txt, level="small_h1", seq_h1=seq_h1, seq_h2=seq_h2)

        paras.append({
            "text": txt,
            "x0": s.x0,
            "start_y0": s.y0,
            "last_y0": s.y0,
            "y1": s.y1,
            "is_q": is_speaker,
            "is_title_or_date": (is_first_page and not paras) or is_date,
        })

    return [p["text"] for p in paras if p["text"].strip()]


def _join_text_inline(a: str, b: str) -> str:
    if not a:
        return b
    if not b:
        return a
    if a[-1].isascii() and a[-1].isalnum() and b[0].isascii() and b[0].isalnum():
        return a + " " + b
    return a + b


def _is_heading_line(txt: str) -> bool:
    t = txt.lstrip("　 ")
    return bool(
        SPEAKER_HEAD.match(t)
        or BIG_H1_RE.match(t)
        or PAREN_H2_RE.match(t)
        or re.match(r"^[一二三四五六七八九十]+、", t)
        or re.match(r"^\d{1,3}[.．、]", t)
    )


def group_horizontal_ocr_paragraphs(
    items: list[tuple[list, str, float]],
    page_w: int,
    page_h: int,
) -> list[str]:
    """Group horizontal OCR (box, text, conf) items into logical paragraphs."""
    if not items:
        return []
    boxes = [b for b, _, _ in items]
    stats = [_box_stats(b) for b in boxes]
    med_h = max(_median([h for _, _, _, h in stats]), 8.0)
    row_thr = max(med_h * 0.6, 4.0)

    # Cluster into visual lines top->bottom, inside left->right
    order = sorted(range(len(items)), key=lambda i: stats[i][1])
    raw_rows: list[list[int]] = []
    for i in order:
        placed = False
        for row in raw_rows:
            if abs(stats[i][1] - stats[row[0]][1]) <= row_thr:
                row.append(i)
                placed = True
                break
        if not placed:
            raw_rows.append([i])

    lines: list[dict] = []
    for row in raw_rows:
        row.sort(key=lambda i: stats[i][0])
        x0 = min(min(p[0] for p in boxes[i]) for i in row)
        x1 = max(max(p[0] for p in boxes[i]) for i in row)
        y0 = min(min(p[1] for p in boxes[i]) for i in row)
        y1 = max(max(p[1] for p in boxes[i]) for i in row)
        txt = ""
        for i in row:
            t = items[i][1].strip()
            if t:
                txt = _join_text_inline(txt, t)
        txt = clean_ocr_text(txt)
        if not txt:
            continue
        # Drop tiny isolated header/footer page numbers at extreme top/bottom
        if (y1 < page_h * 0.06 or y0 > page_h * 0.94) and len(txt) <= 8:
            continue
        lines.append({"x0": x0, "x1": x1, "y0": y0, "y1": y1, "h": y1 - y0, "text": txt})

    if not lines:
        return []

    left_margin = float(np.percentile([l["x0"] for l in lines], 20))
    right_margin = float(np.percentile([l["x1"] for l in lines], 85))
    deltas = [b["y0"] - a["y0"] for a, b in zip(lines, lines[1:]) if 0 < b["y0"] - a["y0"] < med_h * 4]
    pitch = _median(deltas) if deltas else med_h * 1.4

    paras: list[str] = []
    cur: list[dict] = []
    for ln in lines:
        if cur:
            prev = cur[-1]
            gap = ln["y0"] - prev["y1"]
            step = ln["y0"] - prev["y0"]
            new_para = False
            if gap > med_h * 0.85 or (pitch and step > pitch * 1.45):
                new_para = True
            elif ln["x0"] - left_margin >= med_h * 1.3 and prev["x0"] - left_margin < med_h * 0.8:
                new_para = True
            elif _is_heading_line(ln["text"]):
                new_para = True
            elif prev["x1"] < right_margin - med_h * 3.0 and prev["text"][-1] in "。！？：」』":
                new_para = True
            elif len(cur) == 1 and prev["h"] > med_h * 1.25 and abs(ln["h"] - prev["h"]) > med_h * 0.2:
                new_para = True
            if new_para:
                text = ""
                for c in cur:
                    text = _join_text_inline(text, c["text"])
                paras.append(text)
                cur = []
        cur.append(ln)
    if cur:
        text = ""
        for c in cur:
            text = _join_text_inline(text, c["text"])
        paras.append(text)
    return [p for p in paras if p.strip()]


def _run_full_ocr(rgb_clean: np.ndarray, engine_pair=None) -> list[tuple[list, str, float]]:
    kind, engine = engine_pair if engine_pair is not None else _get_full_engine()
    if kind == "rapidocr":
        res = engine(rgb_clean)
        boxes = getattr(res, "boxes", None)
        txts = getattr(res, "txts", None)
        scores = getattr(res, "scores", None)
        if boxes is None or txts is None or len(txts) == 0:
            return []
        return [
            (box.tolist() if hasattr(box, "tolist") else box, str(txt), float(sc))
            for box, txt, sc in zip(boxes, txts, scores)
        ]
    res, _ = engine(rgb_clean)
    return list(res) if res else []


def _run_pool(tasks: list, make_engine, worker_fn, workers: int, intra: int) -> dict:
    """Run per-page OCR across a bounded ThreadPool, reusing one engine per worker."""
    pool: queue.Queue = queue.Queue()
    for _ in range(workers):
        pool.put(make_engine(intra))

    def _run_one(item):
        eng = pool.get()
        try:
            return worker_fn(item, eng)
        finally:
            pool.put(eng)

    results = {}
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for pg, val in ex.map(_run_one, tasks):
            results[pg] = val
    return results


def tesseract_vert(img: str) -> str:
    out_base = img + ".vert"
    cmd = [TESS_EXE, img, out_base, "--tessdata-dir", TESSDATA,
           "-l", "chi_tra_vert", "--psm", "5"]
    subprocess.run(cmd, check=True, capture_output=True)
    txt = Path(out_base + ".txt").read_text(encoding="utf-8", errors="replace")
    return "\n".join(l.replace(" ", "").strip() for l in txt.splitlines() if l.strip())


def ocr_pdf_pages(
    pdf_path: str | Path,
    page_nos: list[int],
    dpi: int = 200,
) -> list[tuple[int, list[str], str]]:
    """OCR selected 1-based scanned pages of a PDF.

    Automatically enables multi-threaded OCR ('多工') when multiple pages need
    OCR and the host has sufficient CPU/RAM, falling back to single-worker safely.
    Returns list of (page_no, paragraphs, engine_name).
    engine_name in {'ppocrv5_vert', 'ppocrv5_horiz', 'blank', 'tesseract_vert'}.
    """
    import pymupdf

    if not page_nos:
        return []
    doc = pymupdf.open(str(pdf_path))
    try:
        # Pass 1 (main thread): render, clean color ink, classify vertical vs horizontal
        rendered: list[tuple[int, np.ndarray, bool, bool]] = []
        vert_tasks: list[tuple[int, np.ndarray]] = []
        for pg in page_nos:
            rgb = clean_color_ink(_render_rgb(doc, pg, dpi=dpi))
            blank = is_blank_page(rgb)
            is_vert = False if blank else detect_vertical_by_projection(rgb)
            rendered.append((pg, rgb, blank, is_vert))
            if is_vert:
                vert_tasks.append((pg, rgb))
    finally:
        doc.close()

    # Pass 2: vertical pages OCR (auto multi-worker when >=2 vertical pages)
    vert_segs_map: dict[int, tuple[int, int, list[ColSeg]]] = {}
    if vert_tasks:
        vw, vintra = choose_ocr_workers(len(vert_tasks))
        if vw > 1:
            try:
                vert_segs_map = _run_pool(
                    vert_tasks,
                    _create_rec_engine,
                    lambda item, eng: (item[0], (item[1].shape[1], item[1].shape[0], ocr_page_columns(item[1], eng))),
                    vw,
                    vintra,
                )
            except Exception:
                vert_segs_map = {}
        if not vert_segs_map:
            rec = _get_rec_engine()
            for pg, rgb in vert_tasks:
                vert_segs_map[pg] = (rgb.shape[1], rgb.shape[0], ocr_page_columns(rgb, rec))

    has_big_h1 = any(
        BIG_H1_RE.match(clean_ocr_text(s.text))
        for _, _, segs in vert_segs_map.values()
        for s in segs if not s.is_margin
    )
    seq_h1, seq_h2 = [0], [0]

    # Reconstruct vertical pages in order; collect pages needing horizontal OCR
    resolved: dict[int, tuple[list[str], str]] = {}
    horiz_tasks: list[tuple[int, np.ndarray]] = []
    for idx, (pg, rgb, blank, is_vert) in enumerate(rendered):
        if blank:
            resolved[pg] = ([], "blank")
            continue
        if is_vert and pg in vert_segs_map:
            W, H, segs = vert_segs_map[pg]
            paras = reconstruct_vertical_paragraphs(
                segs, W, H,
                is_first_page=(idx == 0 and pg == 1),
                has_big_h1=has_big_h1,
                seq_h1=seq_h1,
                seq_h2=seq_h2,
            )
            if paras:
                resolved[pg] = (paras, "ppocrv5_vert")
                continue
        horiz_tasks.append((pg, rgb))

    # Pass 3: horizontal pages OCR (auto multi-worker when >=2 horizontal pages)
    if horiz_tasks:
        hw, hintra = choose_ocr_workers(len(horiz_tasks))
        horiz_items: dict[int, list[tuple[list, str, float]]] = {}
        if hw > 1:
            try:
                horiz_items = _run_pool(
                    horiz_tasks,
                    _create_full_engine,
                    lambda item, eng: (item[0], _run_full_ocr(item[1], eng)),
                    hw,
                    hintra,
                )
            except Exception:
                horiz_items = {}
        for pg, rgb in horiz_tasks:
            items = horiz_items[pg] if pg in horiz_items else _run_full_ocr(rgb)
            if items:
                paras = group_horizontal_ocr_paragraphs(items, rgb.shape[1], rgb.shape[0])
                resolved[pg] = (paras, "ppocrv5_horiz")
                continue
            try:
                img_path = render_page(pdf_path, pg, dpi=300)
                t = tesseract_vert(img_path)
                resolved[pg] = ([t] if t.strip() else [], "tesseract_vert")
            except Exception:
                resolved[pg] = ([], "ppocrv5_horiz")

    return [(pg, resolved[pg][0], resolved[pg][1]) for pg, _, _, _ in rendered]


def ocr_page(pdf_path: str | Path, page_no: int, dpi: int = 200) -> tuple[str, str]:
    """Backward-compatible single-page wrapper returning (joined_text, engine)."""
    res = ocr_pdf_pages(pdf_path, [page_no], dpi=dpi)
    if not res:
        return "", "blank"
    _, paras, eng = res[0]
    return ("\n\n".join(paras), eng)
