import math
import unittest

from ocr.ocr_engines import geometry_to_bbox, normalize_chrome_lens
from tools.workspace_views import ImageCoordinateMapper


class ChromeLensRotationTests(unittest.TestCase):
    def geometry(self, angle):
        return dict(center_x=0.5, center_y=0.5, width=0.2, height=0.02,
                    angle_deg=angle, coordinate_type="NORMALIZED")

    def assertBox(self, actual, expected):
        for value, target in zip(actual, expected):
            self.assertAlmostEqual(value, target)

    def test_rotation_uses_pixel_aspect_ratio(self):
        for angle in (90, -90, 270):
            self.assertBox(geometry_to_bbox(self.geometry(angle), (1000, 2000)),
                           [480, 900, 520, 1100])
        self.assertBox(geometry_to_bbox(self.geometry(0), (1000, 2000)),
                       [400, 980, 600, 1020])
        radius = 120 / math.sqrt(2)
        self.assertBox(geometry_to_bbox(self.geometry(45), (1000, 2000)),
                       [500-radius, 1000-radius, 500+radius, 1000+radius])

    def test_all_levels_keep_rotation_until_display(self):
        geometry = self.geometry(90)
        raw = {"detailed_blocks": [{"text": "Love", "geometry": geometry,
               "lines": [{"text": "Love", "geometry": geometry,
                          "words": [{"text": "Love", "geometry": geometry}]}]}]}
        block = normalize_chrome_lens(raw, {})[0]
        for record in [block, *block["sub_items"]]:
            self.assertBox(ImageCoordinateMapper.record_to_pixels(record, 1000, 2000),
                           [480, 900, 520, 1100])
        self.assertEqual(raw["detailed_blocks"][0]["geometry"], geometry)

    def test_word_only_block_unions_rotated_boxes(self):
        raw = {"word_data": [{"word": "Love", "geometry": self.geometry(90)}]}
        block = normalize_chrome_lens(raw, {})[0]
        self.assertBox(ImageCoordinateMapper.record_to_pixels(block, 1000, 2000),
                       [480, 900, 520, 1100])

    def test_other_engines_unchanged(self):
        self.assertBox(ImageCoordinateMapper.record_to_pixels(
            {"bbox": [0.1, 0.2, 0.3, 0.4], "bbox_coordinate_type": "normalized"},
            1000, 2000), [100, 400, 300, 800])


if __name__ == "__main__":
    unittest.main()
