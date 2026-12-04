from lindex.ocr_router import sort_reading_order


def _h(x, y, w=100, h=20):
    return [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]


def _v(x, y, w=20, h=100):
    return [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]


def test_horizontal_rows_ltr():
    # two rows, input shuffled
    boxes = [_h(200, 0), _h(0, 0), _h(200, 50), _h(0, 50)]
    assert sort_reading_order(boxes) == [1, 0, 3, 2]


def test_vertical_cols_rtl():
    # two vertical columns: right col x=200, left col x=0; input shuffled
    boxes = [_v(0, 100), _v(200, 100), _v(0, 0), _v(200, 0)]
    assert sort_reading_order(boxes) == [3, 1, 2, 0]


def test_single_and_empty():
    assert sort_reading_order([]) == []
    assert sort_reading_order([_h(0, 0)]) == [0]
