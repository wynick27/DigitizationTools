from tools.image_hit_testing import select_ocr_bbox_target


def test_overlapping_boxes_choose_the_one_nearest_the_click():
    targets = [
        (1, 700, 0, 73, (220, 100, 70, 14)),
        (1, 800, 0, 102, (220, 112, 80, 15)),
    ]
    assert select_ocr_bbox_target(targets, 250, 119) == (0, 102)


def test_line_hit_uses_nearest_word_instead_of_line_start():
    targets = [
        (3, 20000, 0, 0, (0, 0, 500, 100)),
        (2, 7500, 0, 87, (0, 40, 500, 15)),
        (1, 400, 0, 97, (160, 41, 25, 13)),
        (1, 800, 0, 102, (220, 41, 60, 13)),
    ]
    assert select_ocr_bbox_target(targets, 190, 48) == (0, 97)
    assert select_ocr_bbox_target(targets, 205, 48) == (0, 102)


def test_exact_word_hit_keeps_that_word_offset():
    targets = [
        (3, 20000, 4, 0, (0, 0, 500, 100)),
        (2, 7500, 4, 87, (0, 40, 500, 15)),
        (1, 800, 4, 102, (220, 41, 60, 13)),
    ]
    assert select_ocr_bbox_target(targets, 240, 48) == (4, 102)
