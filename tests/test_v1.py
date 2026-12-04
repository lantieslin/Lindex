from pathlib import Path
from lindex import db, dictfix, service
from lindex.app import (parse_query, snippet, find_icon, format_para_item,
                        write_import_log, DEFAULT_FONT_PT, MIN_FONT_PT, MAX_FONT_PT,
                        clamp_font_pt)


def test_subject_rename_delete_moves_files():
    con = db.connect(":memory:")
    fid = db.add_file(con, "a.txt", "舊科目")
    assert db.rename_subject(con, "舊科目", "新科目")
    assert db.get_file(con, fid)["subject"] == "新科目"
    assert db.delete_subject(con, "新科目")
    assert db.get_file(con, fid)["subject"] == "未分類"


def test_file_delete_cascades():
    con = db.connect(":memory:")
    fid = db.add_file(con, "a.txt", "S")
    ids = db.add_paragraphs(con, fid, [("甲", None)])
    db.add_tag(con, ids[0], "T")
    db.delete_file(con, fid)
    assert db.get_file(con, fid) is None
    assert db.search(con, "甲") == []
    assert db.paragraphs_by_tag(con, ["T"]) == []


def test_tag_and_filter():
    con = db.connect(":memory:")
    fid = db.add_file(con, "a.txt", "S")
    ids = db.add_paragraphs(con, fid, [("甲乙", None), ("甲丙", None), ("甲乙丙", None)])
    db.add_tag(con, ids[0], "A")
    db.add_tag(con, ids[1], "B")
    db.add_tag(con, ids[2], "A")
    db.add_tag(con, ids[2], "B")
    got = db.search(con, "甲", tags=["A", "B"])
    assert [r["id"] for r in got] == [ids[2]]
    db.remove_tag_from_paragraph(con, ids[2], "A")
    assert db.search(con, "甲", tags=["A", "B"]) == []
    db.delete_tag(con, "A")
    assert db.list_all_tags(con) == [{"name": "B", "count": 2}]


def test_simplified_traditional_search():
    con = db.connect(":memory:")
    fid = db.add_file(con, "a.txt", "S")
    ids = db.add_paragraphs(con, fid, [("傳承之學", None)])
    assert [r["id"] for r in db.search(con, "傳承")] == ids
    # 簡體查繁體：同一詞 OpenCC 變體聯集
    assert [r["id"] for r in db.search(con, "传承")] == ids


def test_dictfix_user_mapping_and_simplified_repair(tmp_path):
    u = tmp_path / "user.txt"
    u.write_text("傅承→傳承\n座談\n", encoding="utf-8")
    assert dictfix.correct("傅承之學", user_dict=u) == "傳承之學"
    # 簡體混入修復：座谈 -> 座談
    assert dictfix.correct("座谈會", user_dict=u) == "座談會"
    # 子字串展開不重複（出弟子->傑出弟子 不可把 傑出弟子 變成 傑傑出弟子）
    assert dictfix.correct("傑出弟子", user_dict=u) == "傑出弟子"
    assert dictfix.correct("培養出弟子", user_dict=u) == "培養傑出弟子"


def test_clean_ocr_text_preserves_classical_trad_and_fixes_quote():
    from lindex.ocr_router import clean_ocr_text
    assert clean_ocr_text("范仲淹與公孫丑、子游、詩云、咸淳") == "范仲淹與公孫丑、子游、詩云、咸淳"
    assert clean_ocr_text("我們不知道什麼叫做一測試句子」，") == "我們不知道什麼叫做「測試句子」，"
    # Balanced quotes stay untouched
    assert clean_ocr_text("所謂「一心一意」") == "所謂「一心一意」"


def test_recorrect_skips_edited():
    con = db.connect(":memory:")
    fid = db.add_file(con, "a.txt", "S")
    ids = db.add_paragraphs(con, fid, [("傅承", None), ("傅承", None)])
    con.execute("UPDATE paragraphs SET edited=1 WHERE id=?", (ids[1],))
    n = service.recorrect_paragraphs(con)
    assert n == 1
    assert db.get_paragraph(con, ids[0])["text"] == "傳承"
    assert db.get_paragraph(con, ids[1])["text"] == "傅承"


def test_query_parse_and_snippet():
    assert parse_query("甲 乙|丙") == [["甲", "乙"], ["丙"]]
    assert parse_query('"全文檢索" 甲') == [["全文檢索", "甲"]]
    assert parse_query("") == []
    s = snippet("0123456789傳承0123456789", ["傳承"], width=10)
    assert "傳承" in s


def test_icon_is_lindex_ico():
    p = find_icon()
    assert p is not None and Path(p).name == "Lindex.ico"


def test_format_para_item_numbering_and_fulltext():
    long_txt = "甲" * 150
    row = {"subject": "測試科目", "path": r"D:\a\sample.pdf", "page_no": 1, "ord": 3, "text": long_txt}
    # Browsing mode (no keywords): 1-based paragraph number + full text
    browsing = format_para_item(row, [], [{"name": "重點"}])
    assert browsing.startswith("[測試科目] sample.pdf・p.1・第4段 #重點\n")
    assert long_txt in browsing
    # Search mode: uses snippet around keyword
    searching = format_para_item(row, ["甲"])
    assert "第4段" in searching and len(searching.splitlines()[1]) <= 102


def test_write_import_log(tmp_path):
    dbp = tmp_path / "lindex.db"
    try:
        raise RuntimeError("boom")
    except RuntimeError as e:
        lp = write_import_log("bad.pdf", "exception: boom", exc=e, db_path=dbp)
    assert lp == tmp_path / "import.log"
    content = lp.read_text(encoding="utf-8")
    assert "bad.pdf" in content and "RuntimeError: boom" in content


def test_font_scaling(tmp_path, monkeypatch):
    assert DEFAULT_FONT_PT == 12
    assert clamp_font_pt(1) == MIN_FONT_PT
    assert clamp_font_pt(99) == MAX_FONT_PT
    assert clamp_font_pt(14) == 14

    monkeypatch.setenv("Lindex_DB", str(tmp_path / "t.db"))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from lindex.app import MainWindow
    mw = MainWindow()
    try:
        mw._apply_font_pt(DEFAULT_FONT_PT, persist=False)
        assert mw.app.font().pointSize() == 12
        assert mw.editor.font().pointSize() == 12
        assert mw.btn_font_reset.text() == "12pt"
        assert "font-size" not in mw.hint.styleSheet()
        assert "font-size" not in mw.logo.styleSheet()

        mw._apply_font_pt(16, persist=False)
        assert mw.app.font().pointSize() == 16
        assert mw.editor.font().pointSize() == 16
        assert mw.btn_font_reset.text() == "16pt"
        assert mw.left.width() >= 300
    finally:
        mw.con.close()
        mw.w.close()


def test_list_importable_files_first_level_only(tmp_path):
    (tmp_path / "a.txt").write_text("hi", encoding="utf-8")
    (tmp_path / "b.PDF").write_bytes(b"%PDF")
    (tmp_path / "~$temp.docx").write_bytes(b"lock")
    (tmp_path / "note.md").write_text("skip", encoding="utf-8")
    sub = tmp_path / "nested"
    sub.mkdir()
    (sub / "c.txt").write_text("nested", encoding="utf-8")
    got = [p.name for p in service.list_importable_files(tmp_path)]
    assert got == ["a.txt", "b.PDF"]


def test_file_rename_display_only_and_batch_tag(tmp_path):
    con = db.connect(tmp_path / "t.db")
    p = tmp_path / "orig.txt"
    p.write_text("第一段\n\n第二段", encoding="utf-8")
    r = service.import_file(con, str(p), "科目A")
    fid = r["file_id"]
    assert db.rename_file(con, fid, "自訂顯示名.txt")
    info = db.get_file(con, fid)
    assert info["name"] == "自訂顯示名.txt"
    assert info["path"] == str(p)
    assert p.exists()  # original disk file untouched
    # Display name shows in search and format_para_item
    hits = db.search(con, "第一段")
    assert hits[0]["display_name"] == "自訂顯示名.txt"
    assert "自訂顯示名.txt" in format_para_item(hits[0], [])
    # Re-import same path preserves custom display_name
    r2 = service.import_file(con, str(p), "科目A")
    assert db.get_file(con, r2["file_id"])["name"] == "自訂顯示名.txt"
    # Batch tag all paragraphs of file
    n = db.add_tag_to_file(con, r2["file_id"], "重點")
    assert n == 2
    assert len(db.get_file_paragraphs(con, r2["file_id"])) == 2
    assert len(db.search(con, "第一段", tags=["重點"])) == 1
    assert len(db.search(con, "第二段", tags=["重點"])) == 1
    con.close()


def test_db_migrates_legacy_files_table(tmp_path):
    import sqlite3
    dbp = tmp_path / "legacy.db"
    raw = sqlite3.connect(str(dbp))
    raw.executescript("""
        CREATE TABLE subjects(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE NOT NULL, parent_id INTEGER, created_at REAL NOT NULL);
        CREATE TABLE files(id INTEGER PRIMARY KEY AUTOINCREMENT, path TEXT UNIQUE NOT NULL, subject_id INTEGER NOT NULL, mtime REAL, size INTEGER, parser TEXT, status TEXT, error TEXT);
        INSERT INTO subjects(name, created_at) VALUES('S', 0);
        INSERT INTO files(path, subject_id, parser, status, error) VALUES('C:\\a\\old.txt', 1, '.txt', 'parsed', '');
    """)
    raw.commit()
    raw.close()
    con = db.connect(dbp)
    files = db.list_files(con)
    assert files[0]["name"] == "old.txt"
    assert db.rename_file(con, files[0]["id"], "新名.txt")
    assert db.list_files(con)[0]["name"] == "新名.txt"
    con.close()


def test_update_file_path_and_duplicate_guard(tmp_path):
    con = db.connect(tmp_path / "t.db")
    p1 = tmp_path / "a.txt"
    p2 = tmp_path / "b.txt"
    p1.write_text("第一段", encoding="utf-8")
    p2.write_text("第二段", encoding="utf-8")
    f1 = service.import_file(con, str(p1), "科目A")["file_id"]
    f2 = service.import_file(con, str(p2), "科目A")["file_id"]
    db.rename_file(con, f1, "自訂名.txt")

    moved = tmp_path / "moved_a.txt"
    moved.write_text("第一段", encoding="utf-8")
    assert db.update_file_path(con, f1, str(moved))
    info = db.get_file(con, f1)
    assert info["path"] == str(moved)
    assert info["name"] == "自訂名.txt"
    assert len(db.get_file_paragraphs(con, f1)) == 1

    import pytest
    with pytest.raises(ValueError, match="已存在"):
        db.update_file_path(con, f2, str(moved))
    con.close()


def test_safe_backup_and_restore_wal(tmp_path):
    import pytest
    live = tmp_path / "live.db"
    bak = tmp_path / "backup.db"
    con = db.connect(live)
    fid = db.add_file(con, str(tmp_path / "orig.txt"), "科目A")
    pids = db.add_paragraphs(con, fid, [("資料庫備份測試", 1)])
    db.add_tag(con, pids[0], "重要")

    # Backup while connection is still open in WAL mode
    db.backup_db(con, bak)
    assert bak.exists()
    db.validate_backup_db(bak)

    # Reject invalid / non-Lindex file without touching live DB
    bad = tmp_path / "bad.db"
    bad.write_text("not a sqlite file", encoding="utf-8")
    with pytest.raises(ValueError):
        db.validate_backup_db(bad)

    # Mutate live DB, then restore from backup
    db.delete_file(con, fid)
    assert db.search(con, "備份測試") == []
    con.close()

    db.restore_db(bak, live)
    con2 = db.connect(live)
    hits = db.search(con2, "備份測試", tags=["重要"])
    assert len(hits) == 1
    assert hits[0]["subject"] == "科目A"
    con2.close()


def test_relocate_missing_file_and_ui_restore(tmp_path, monkeypatch):
    monkeypatch.setenv("Lindex_DB", str(tmp_path / "app.db"))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from lindex.app import MainWindow

    mw = MainWindow()
    try:
        missing = tmp_path / "missing.txt"
        fid = db.add_file(mw.con, str(missing), "科目A")
        db.add_paragraphs(mw.con, fid, [("跨機還原段落", 1)])
        mw.refresh_all()

        # Backup via MainWindow
        bak = tmp_path / "safe.db"
        mw.backup_database(bak)

        # User clicks "否" -> path unchanged, returns None
        info = db.get_file(mw.con, fid)
        monkeypatch.setattr(mw, "_ask_yes_no", lambda *a, **k: False)
        assert mw._resolve_or_relocate_file(info) is None
        assert db.get_file(mw.con, fid)["path"] == str(missing)

        # User clicks "是" and picks new file -> DB path updated and returned
        relocated = tmp_path / "relocated.txt"
        relocated.write_text("新位置", encoding="utf-8")
        monkeypatch.setattr(mw, "_ask_yes_no", lambda *a, **k: True)
        monkeypatch.setattr(
            mw._Q["QFileDialog"],
            "getOpenFileName",
            staticmethod(lambda *a, **k: (str(relocated), "")),
        )
        got = mw._resolve_or_relocate_file(info)
        assert got == relocated
        assert db.get_file(mw.con, fid)["path"] == str(relocated)

        # Delete file then one-click restore -> data returns and undo stack cleared
        mw._undo.append({"dummy": 1})
        db.delete_file(mw.con, fid)
        mw.refresh_all()
        assert db.search(mw.con, "跨機還原段落") == []

        mw.restore_database(bak)
        assert mw._undo == []
        assert len(db.search(mw.con, "跨機還原段落")) == 1
    finally:
        mw.con.close()
        mw.w.close()


def test_ui_empty_states_search_clear_and_roles(tmp_path, monkeypatch):
    monkeypatch.setenv("Lindex_DB", str(tmp_path / "ui.db"))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from lindex.app import MainWindow

    mw = MainWindow()
    try:
        # 1. Fresh DB empty state + disabled paragraph buttons + search clear button + roles
        assert mw.q.isClearButtonEnabled()
        assert mw.btn_search.property("role") == "primary"
        assert mw.btn_save.property("role") == "primary"
        assert mw.btn_del.property("role") == "danger"
        assert not mw.empty_label.isHidden()
        assert mw.list.isHidden()
        assert "檔案庫目前是空的" in mw.empty_label.text()
        assert not mw.btn_save.isEnabled()

        # 2. Populate 2 paragraphs -> list shown, empty_label hidden, action buttons enabled
        fid = db.add_file(mw.con, str(tmp_path / "doc.txt"), "科目A")
        pids = db.add_paragraphs(mw.con, fid, [("第一段內容", 1), ("第二段內容", 1)])
        mw.refresh_all()
        assert mw.empty_label.isHidden()
        assert not mw.list.isHidden()
        assert mw.btn_save.isEnabled()

        # 3. No-match search shows helpful empty state; clearing search auto-restores
        mw.q.setText("完全不存在的詞")
        mw.on_search()
        assert not mw.empty_label.isHidden()
        assert "找不到符合條件的段落" in mw.empty_label.text()
        assert "完全不存在的詞" in mw.empty_label.text()
        assert not mw.btn_save.isEnabled()

        mw.q.clear()  # triggers textChanged auto-reset
        assert mw.empty_label.isHidden()
        assert mw.list.count() == 2

        # 4. Saving second paragraph keeps selection on second paragraph
        mw.list.setCurrentRow(1)
        mw.editor.setPlainText("第二段已修改")
        mw.on_save()
        assert mw._cur()["id"] == pids[1]
        assert db.get_paragraph(mw.con, pids[1])["text"] == "第二段已修改"
    finally:
        mw.con.close()
        mw.w.close()
