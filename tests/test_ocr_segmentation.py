import numpy as np
from lindex import extract, ocr_router


def test_clean_color_ink_removes_blue_red_keeps_black():
    img = np.full((20, 20, 3), 255, dtype=np.uint8)
    img[2:6, 2:6] = [20, 20, 20]      # dark black print -> keep
    img[8:12, 8:12] = [60, 120, 230]  # blue pen -> erase
    img[14:18, 14:18] = [220, 60, 60] # red pen -> erase
    out = ocr_router.clean_color_ink(img)
    assert out[4, 4].tolist() == [20, 20, 20]
    assert out[10, 10].tolist() == [255, 255, 255]
    assert out[16, 16].tolist() == [255, 255, 255]


def test_detect_vertical_vs_horizontal_by_projection():
    # Synthetic vertical page: 8 narrow vertical columns
    v_img = np.full((600, 800, 3), 255, dtype=np.uint8)
    for col in range(8):
        x0 = 100 + col * 80
        v_img[80:520, x0:x0 + 24] = 0
    assert ocr_router.detect_vertical_by_projection(v_img) is True

    # Synthetic horizontal page: 10 wide horizontal lines
    h_img = np.full((800, 600, 3), 255, dtype=np.uint8)
    for row in range(10):
        y0 = 100 + row * 60
        h_img[y0:y0 + 20, 80:520] = 0
    assert ocr_router.detect_vertical_by_projection(h_img) is False

    # Blank page
    blank = np.full((400, 400, 3), 255, dtype=np.uint8)
    assert ocr_router.is_blank_page(blank) is True


def test_clean_ocr_text_standard_unicode_no_pua():
    s = ocr_router.clean_ocr_text("象日:﹁己經規誠﹂(上)o")
    assert s == "象曰：「已經規誡」（上）。"
    # Verify _KEEP_TRAD characters aren't over-converted
    assert ocr_router.clean_ocr_text("這才念了台面") == "這才念了台面"


def test_reconstruct_vertical_paragraphs_standard_numbers():
    # Simulate 4 vertical columns (right->left): title, small_h1, paren_h2 + continuation
    segs = [
        ocr_router.ColSeg(500, 530, 80, 360, "測試講義標題", 0.99),
        ocr_router.ColSeg(420, 450, 80, 260, "一、章節標題", 0.99),
        ocr_router.ColSeg(340, 370, 120, 540, "一項目說明:這是第一項內容，", 0.99),
        ocr_router.ColSeg(260, 290, 160, 400, "接續說明整體工作流程。", 0.99),
    ]
    paras = ocr_router.reconstruct_vertical_paragraphs(segs, 600, 600, is_first_page=True)
    assert paras[0] == "測試講義標題"
    assert paras[1] == "一、章節標題"
    assert paras[2].startswith("（一）項目說明：這是第一項內容，")
    assert "接續說明整體工作流程。" in paras[2]
    # Ensure no private-use-area glyphs leaked into output
    assert all(not (0xE000 <= ord(ch) <= 0xF8FF) for p in paras for ch in p)


def test_group_horizontal_ocr_paragraphs():
    def box(x0, y0, x1, y1):
        return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]

    items = [
        (box(100, 100, 500, 130), "第一段第一行未結束", 0.99),
        (box(100, 140, 420, 170), "接續第一段並結束。", 0.99),
        (box(160, 220, 500, 250), "第二段縮排開始。", 0.99),
        (box(280, 960, 320, 985), "1", 0.99),  # footer page number -> dropped
    ]
    paras = ocr_router.group_horizontal_ocr_paragraphs(items, 600, 1000)
    assert paras == ["第一段第一行未結束接續第一段並結束。", "第二段縮排開始。"]


def test_extract_pdf_textonly_logical_paragraphs(tmp_path):
    import pymupdf

    pdf_path = tmp_path / "sample.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((72, 100), "Title Heading", fontsize=18)
    page.insert_text((72, 140), "First paragraph line one continues", fontsize=12)
    page.insert_text((72, 156), "and finishes here.", fontsize=12)
    page.insert_text((72, 200), "Second paragraph after vertical gap.", fontsize=12)
    doc.save(pdf_path)
    doc.close()

    paras, scanned = extract.extract_pdf_textonly(pdf_path)
    assert scanned == []
    assert len(paras) == 3
    assert all(pg == 1 for _, pg in paras)
    assert paras[0][0] == "Title Heading"
    assert "First paragraph line one continues" in paras[1][0]
    assert "and finishes here." in paras[1][0]
    assert paras[2][0] == "Second paragraph after vertical gap."


def test_choose_ocr_workers_auto_limits():
    # Single page or low CPU -> single worker
    assert ocr_router.choose_ocr_workers(1, cpu_count=8, avail_ram_gb=16.0) == (1, 0)
    assert ocr_router.choose_ocr_workers(8, cpu_count=2, avail_ram_gb=16.0) == (1, 0)
    # Tight RAM -> gracefully falls back to single worker
    assert ocr_router.choose_ocr_workers(8, cpu_count=8, avail_ram_gb=1.5) == (1, 0)
    # 8-core machine with 3.6 GB available RAM -> sweet spot (3 workers, 2 intra threads)
    assert ocr_router.choose_ocr_workers(8, cpu_count=8, avail_ram_gb=3.6) == (3, 2)
    # Capped by page count and max 4 workers
    assert ocr_router.choose_ocr_workers(2, cpu_count=8, avail_ram_gb=16.0) == (2, 3)
    assert ocr_router.choose_ocr_workers(20, cpu_count=16, avail_ram_gb=32.0) == (4, 3)


def test_run_pool_preserves_pages_and_reuses_engines():
    created = []

    def make_eng(intra):
        eng = {"id": len(created), "intra": intra}
        created.append(eng)
        return eng

    tasks = [(pg, f"p{pg}") for pg in range(1, 7)]
    res = ocr_router._run_pool(
        tasks,
        make_eng,
        lambda item, eng: (item[0], f"{item[1]}:{eng['intra']}"),
        workers=3,
        intra=2,
    )
    assert len(created) == 3
    assert res == {pg: f"p{pg}:2" for pg in range(1, 7)}
