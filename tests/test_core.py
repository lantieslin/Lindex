from lindex import db, extract, dictfix, service


def test_subject_file_para_tag_search(tmp_path):
    con = db.connect(":memory:")
    fid = db.add_file(con, "a.txt", "國文")
    ids = db.add_paragraphs(con, fid, [("第一段範例文字", None), ("第二段檢索測試", None)])
    assert len(ids) == 2
    db.add_tag(con, ids[0], "筆記")
    assert db.search(con, "檢索")[0]["id"] == ids[1]
    assert db.paragraphs_by_tag(con, ["筆記"])[0]["id"] == ids[0]


def test_split_blank():
    assert extract.split_blank_lines("a\n\nb\nc\n\n") == ["a", "b\nc"]


def test_txt_big5(tmp_path):
    p = tmp_path / "t.txt"
    p.write_bytes("甲\n\n乙".encode("cp950"))
    assert [x for x, _ in extract.extract_txt(p)] == ["甲", "乙"]


def test_dictfix():
    assert "傳承" in dictfix.correct("傅承")


def test_import_txt(tmp_path):
    con = db.connect(":memory:")
    p = tmp_path / "s.txt"
    p.write_text("第一段\n\n第二段", encoding="utf-8")
    r = service.import_file(con, str(p), "歷史")
    assert r["ok"] and r["paragraphs"] == 2
    assert len(db.search(con, "第二段")) == 1


def test_import_docx_pptx(tmp_path):
    from docx import Document
    from pptx import Presentation
    con = db.connect(":memory:")
    dx = tmp_path / "t.docx"
    d = Document()
    d.add_paragraph("甲")
    d.add_paragraph("")
    d.add_paragraph("乙")
    d.save(dx)
    assert service.import_file(con, str(dx), "S")["paragraphs"] == 2
    px = tmp_path / "t.pptx"
    prs = Presentation()
    for txt in ("頁一", "頁二"):
        sl = prs.slides.add_slide(prs.slide_layouts[6])
        sl.shapes.add_textbox(10, 10, 100, 100).text_frame.text = txt
    prs.save(px)
    assert service.import_file(con, str(px), "S")["paragraphs"] == 2


def test_legacy_degrades(tmp_path):
    con = db.connect(":memory:")
    f = tmp_path / "fake.doc"
    f.write_bytes(b"junk")
    r = service.import_file(con, str(f), "S")
    assert r["status"] == "partial" and "docx" in r["error"]
