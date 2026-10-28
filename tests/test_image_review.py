import copy
import json
import os
import tempfile
import unittest
from pathlib import Path

from PyQt6.QtGui import QColor, QImage

from tools.image_review.models import (
    CropSegment,
    NamingPolicy,
    ReviewItem,
    ReviewMode,
)
from tools.image_review.matching import match_entry
from tools.image_review.service import ImageReviewService, OverrideStore
from tools.image_review.sources import (
    DictionarySliceSource,
    ImageAuditSource,
    MarkdownImageSource,
    dictionary_item_id,
)


class ImageReviewTests(unittest.TestCase):
    def test_legacy_audit_override_remains_filename_keyed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "overrides.json"
            path.write_text(json.dumps({
                "old.jpg": {
                    "entry_id": "1", "headword": "word", "pdf_page": 8,
                    "box": [0.1, 0.2, 0.3, 0.4], "action": "attach",
                }
            }), encoding="utf-8")
            store = OverrideStore(path)
            store.load()
            item = ReviewItem(
                "item", ReviewMode.MARKDOWN_IMAGES, "word", 8,
                [CropSegment("segment", 8, (10, 20, 40, 60))],
                original_name="old.jpg",
                output_name="new.jpg",
                metadata={
                    "legacy_key": "old.jpg",
                    "legacy_box": [0.1, 0.2, 0.3, 0.4],
                    "entry_id": "1",
                    "headword": "word",
                },
            )
            store.save([item])
            payload = json.loads(path.read_text(encoding="utf-8"))
            self.assertNotIn("version", payload)
            self.assertNotIn("old.jpg", payload)
            self.assertEqual(payload["new.jpg"]["box"], [0.1, 0.2, 0.3, 0.4])
    def test_markdown_scan_preserves_reference_span_and_bbox(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "book.md"
            text = (
                "<12>\n正文\n"
                '<img src="imgs/img_in_image_box_10_20_110_220.jpg" alt="Image">\n'
                "尾部\n"
            )
            path.write_text(text, encoding="utf-8")

            source = MarkdownImageSource(path)
            items = source.scan()

            self.assertEqual(len(items), 1)
            item = items[0]
            self.assertEqual(item.page, 12)
            self.assertEqual(item.segments[0].bbox, (10.0, 20.0, 110.0, 220.0))
            start, end = item.source_span
            self.assertEqual(text[start:end], item.original_ref)

    def test_persistence_failure_is_reported_without_raising(self):
        class FailingStore:
            def save(self, _items, _fingerprint=None):
                raise OSError("read only")

        with tempfile.TemporaryDirectory() as directory:
            source_path = str(Path(directory) / "source.txt")
            Path(source_path).write_text("entry", encoding="utf-8")
            item = ReviewItem(
                "entry",
                ReviewMode.DICTIONARY_SLICES,
                "entry",
                1,
                [CropSegment("segment", 1, (0, 0, 20, 20))],
                source_path=source_path,
                dirty=True,
            )
            page = QImage(50, 50, QImage.Format.Format_RGB888)
            page.fill(QColor("white"))
            service = ImageReviewService(
                lambda _page: page, {"export_dir": directory}
            )
            report, _text = service.apply([item], FailingStore())
            self.assertFalse(report.ok)
            self.assertIn("覆盖记录保存失败", report.errors[item.item_id])
            self.assertTrue(item.dirty)
    def test_output_collision_gets_stable_numeric_suffix(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "page_1_001.jpg"
            target.write_bytes(b"existing")
            item = ReviewItem(
                "item", ReviewMode.DICTIONARY_SLICES, "item", 1
            )
            resolved = ImageReviewService._resolve_collision(item, str(target))
            self.assertEqual(os.path.basename(resolved), "page_1_001_2.jpg")
            item.output_name = target.name
            self.assertEqual(
                ImageReviewService._resolve_collision(item, str(target)),
                str(target.resolve()),
            )
    def test_dictionary_item_id_is_stable_and_source_specific(self):
        first = dictionary_item_id("a.txt", "left", "見出し", 3, 2)
        self.assertEqual(first, dictionary_item_id("a.txt", "left", "見出し", 3, 2))
        self.assertNotEqual(first, dictionary_item_id("b.txt", "left", "見出し", 3, 2))

    def test_export_worker_loads_applied_slice_overrides(self):
        from ocr.ocr_worker import ImageExportWorker
        from tools.image_review.sources import default_override_path

        with tempfile.TemporaryDirectory() as directory:
            source_path = str(Path(directory) / "source.txt")
            Path(source_path).write_text("<1>\nword", encoding="utf-8")
            item_id = dictionary_item_id(source_path, "left", "word", 1, 1)
            item = ReviewItem(
                item_id,
                ReviewMode.DICTIONARY_SLICES,
                "word",
                1,
                [CropSegment(f"{item_id}:0", 1, (1, 2, 30, 40))],
                source_path=source_path,
                sequence=1,
                dirty=False,
            )
            item.output_name = "page_1_001.jpg"
            store = OverrideStore(default_override_path(
                source_path, ReviewMode.DICTIONARY_SLICES, {}, "left"
            ))
            store.save([item])
            worker = ImageExportWorker(
                [],
                {
                    "_image_export_source_path": source_path,
                    "ocr_json_path": directory,
                    "page_offset": 0,
                },
                "json",
                directory,
                "left",
            )
            self.assertIn(item_id, worker.slice_overrides)
            self.assertEqual(
                worker.slice_overrides[item_id]["output_name"], "page_1_001.jpg"
            )
    def test_sequential_apply_keeps_later_markdown_spans_and_ids(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "imgs").mkdir()
            path = root / "book.md"
            original = (
                "<3>\n"
                "![a](imgs/img_in_image_box_1_2_10_20.jpg)\n"
                "![b](imgs/img_in_image_box_21_22_40_50.jpg)\n"
            )
            path.write_text(original, encoding="utf-8")
            source = MarkdownImageSource(path)
            items = source.scan()
            original_ids = [item.item_id for item in items]
            page = QImage(100, 100, QImage.Format.Format_RGB888)
            page.fill(QColor("white"))
            service = ImageReviewService(lambda _page: page)
            store = OverrideStore(str(path) + ".image-review.json")

            items[0].naming_policy = NamingPolicy.PAGE_BBOX
            items[0].segments[0].bbox = (2, 3, 12, 23)
            items[0].dirty = True
            first_report, updated = service.apply(
                [items[0]], store, original, catalog_items=items
            )
            self.assertTrue(first_report.ok)
            start, end = items[1].source_span
            self.assertEqual(updated[start:end], items[1].original_ref)

            items[1].naming_policy = NamingPolicy.PAGE_BBOX
            items[1].segments[0].bbox = (20, 25, 45, 55)
            items[1].dirty = True
            second_report, updated = service.apply(
                [items[1]], store, updated, catalog_items=items
            )
            self.assertTrue(second_report.ok)
            self.assertEqual(
                original_ids,
                [item.item_id for item in MarkdownImageSource(path).scan()],
            )
    def test_multibox_compose_uses_final_order_and_size(self):
        pages = {
            1: QImage(100, 100, QImage.Format.Format_RGB888),
            2: QImage(100, 100, QImage.Format.Format_RGB888),
        }
        pages[1].fill(QColor("red"))
        pages[2].fill(QColor("blue"))
        item = ReviewItem(
            "entry",
            ReviewMode.DICTIONARY_SLICES,
            "entry",
            1,
            [
                CropSegment("b", 2, (0, 0, 30, 40), order=1),
                CropSegment("a", 1, (0, 0, 20, 10), order=0),
            ],
            metadata={"orientation": "horizontal"},
        )
        service = ImageReviewService(lambda page: pages[page])

        result = service.compose(item)

        self.assertEqual(result.width(), 50)
        self.assertEqual(result.height(), 80)

    def test_apply_patches_only_markdown_image_reference(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image_dir = root / "imgs"
            image_dir.mkdir()
            markdown_path = root / "book.md"
            original = (
                "<7>\n"
                "不可改动的正文\n"
                "![图](imgs/img_in_image_box_1_2_20_30.jpg)\n"
                "结尾也不可改动\n"
            )
            markdown_path.write_text(original, encoding="utf-8")
            source = MarkdownImageSource(markdown_path)
            item = source.scan()[0]
            item.segments[0].bbox = (5, 6, 35, 46)
            item.naming_policy = NamingPolicy.PAGE_BBOX
            item.dirty = True
            page = QImage(100, 100, QImage.Format.Format_RGB888)
            page.fill(QColor("white"))
            service = ImageReviewService(lambda _page: page)
            store = OverrideStore(str(markdown_path) + ".image-review.json")
            preview = service.preview_html(item, original)
            self.assertIn("data:image/png;base64,", preview)
            self.assertIn("<img", preview)

            report, updated = service.apply([item], store, original)

            self.assertTrue(report.ok)
            self.assertIn("page_7_5_6_35_46.jpg", updated)
            self.assertIn("不可改动的正文", updated)
            self.assertIn("结尾也不可改动", updated)
            self.assertTrue((image_dir / "page_7_5_6_35_46.jpg").exists())
            payload = json.loads(
                Path(store.path).read_text(encoding="utf-8")
            )
            self.assertEqual(payload["version"], 1)
            self.assertIn(item.item_id, payload["items"])


    def test_audit_source_loads_page_entry_caption_and_ignore(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image_dir = root / "imgs"
            image_dir.mkdir()
            source_path = root / "book.txt"
            source_path.write_text("<1>\nentry", encoding="utf-8")
            map_path = root / "book_image_map.tsv"
            map_path.write_text(
                "page\tpdf_page\timage\tstatus\tentry_id\theadword\tlayout_caption\n"
                "1\t5\timg_in_image_box_10_20_40_60.jpg\tmatched\te1\t词条\t原图注\n",
                encoding="utf-8",
            )
            override_path = root / "book_image_overrides.json"
            override_path.write_text(json.dumps({
                "img_in_image_box_10_20_40_60.jpg": {
                    "entry_id": "e2", "headword": "新词条", "pdf_page": 5,
                    "box": [0.1, 0.2, 0.3, 0.4],
                    "caption": "新图注", "action": "ignore",
                }
            }, ensure_ascii=False), encoding="utf-8")
            source = ImageAuditSource(source_path, {
                "image_review_map_path": str(map_path),
                "image_review_overrides_path": str(override_path),
                "image_review_image_dir": str(image_dir),
            })
            items = source.scan()
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0].entry_id, "e2")
            self.assertEqual(items[0].caption, "新图注")
            self.assertTrue(items[0].ignored)
            self.assertEqual(items[0].segments, [])
            self.assertEqual(
                items[0].metadata["legacy_normalized_box"],
                [0.1, 0.2, 0.3, 0.4],
            )

    def test_txt_markdown_uses_configured_image_base_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            document = root / "book.txt"
            image_base = root / "assets"
            image_path = image_base / "figures" / "sample.png"
            image_path.parent.mkdir(parents=True)
            image = QImage(12, 9, QImage.Format.Format_RGB888)
            image.fill(QColor("green"))
            image.save(str(image_path))
            document.write_text(
                "<1>\n![sample](figures/sample.png)",
                encoding="utf-8",
            )

            items = ImageAuditSource(
                document,
                {
                    "markup_mode_left": "markdown",
                    "image_base_dir": str(image_base),
                },
                "left",
            ).scan()

            self.assertEqual(len(items), 1)
            self.assertEqual(
                os.path.normcase(items[0].metadata["local_path"]),
                os.path.normcase(str(image_path)),
            )
            self.assertEqual(items[0].status, "missing_bbox")
    def test_dictionary_source_scans_only_entries_touching_current_page(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "book.txt"
            path.write_text(
                "<1>\nword1\nbody one\n<2>\ncontinued\nword2\nbody two\n"
                "<3>\nword3\nbody three",
                encoding="utf-8",
            )
            source = DictionarySliceSource(
                {
                    1: "word1\nbody one",
                    2: "continued\nword2\nbody two",
                    3: "word3\nbody three",
                },
                r"^(word\d)",
                1,
                str(path),
                "left",
            )

            page_two = source.scan_page(2)

            self.assertEqual([item.label for item in page_two], ["word1", "word2"])
            self.assertNotIn("word3", [item.label for item in page_two])
            self.assertIn(2, page_two[0].metadata["pages"])
    def test_metadata_only_apply_does_not_recrop_image(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image_path = root / "old.jpg"
            image = QImage(20, 20, QImage.Format.Format_RGB888)
            image.fill(QColor("red"))
            image.save(str(image_path))
            original_bytes = image_path.read_bytes()
            item = ReviewItem(
                "image", ReviewMode.MARKDOWN_IMAGES, "词条", 1,
                original_name="old.jpg", source_path=str(root / "book.txt"),
                metadata={
                    "local_path": str(image_path), "entry_id": "entry",
                    "headword": "词条", "caption": "更新后的图注",
                    "action": "ignore", "legacy_key": "old.jpg",
                },
                dirty=True, metadata_dirty=True,
            )
            store = OverrideStore(root / "overrides.json")
            store.legacy_mode = True
            service = ImageReviewService(
                lambda _page: (_ for _ in ()).throw(AssertionError("must not load page"))
            )
            report, _ = service.apply([item], store)
            self.assertTrue(report.ok)
            self.assertEqual(image_path.read_bytes(), original_bytes)
            payload = json.loads(Path(store.path).read_text(encoding="utf-8"))
            self.assertEqual(payload["old.jpg"]["action"], "ignore")
            self.assertEqual(payload["old.jpg"]["caption"], "更新后的图注")

    def test_entry_preview_contains_text_and_attached_images_but_not_ignored(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            attached_path = root / "attached.png"
            image = QImage(12, 10, QImage.Format.Format_RGB888)
            image.fill(QColor("red"))
            image.save(str(attached_path))
            page = QImage(40, 40, QImage.Format.Format_RGB888)
            page.fill(QColor("white"))
            entry = ReviewItem(
                "entry", ReviewMode.DICTIONARY_SLICES, "词条", 1,
                [CropSegment("text", 1, (0, 0, 20, 20))],
                metadata={"text": "词条正文", "side": "left"},
            )
            attached = ReviewItem(
                "attached", ReviewMode.MARKDOWN_IMAGES, "图", 1,
                original_name="attached.png",
                metadata={
                    "local_path": str(attached_path), "entry_id": "entry",
                    "caption": "图片说明", "action": "attach",
                },
            )
            ignored = copy.deepcopy(attached)
            ignored.item_id = "ignored"
            ignored.metadata["caption"] = "不应显示"
            ignored.metadata["action"] = "ignore"
            service = ImageReviewService(lambda _page: page)
            preview = service.entry_preview_html(entry, [attached, ignored])
            self.assertIn("词条正文", preview)
            self.assertIn("图片说明", preview)
            self.assertNotIn("不应显示", preview)
            self.assertGreaterEqual(preview.count("data:image/png;base64,"), 2)

    def test_ocr_match_result_keeps_multiple_pages_and_orientation(self):
        class Mapper:
            def find_bboxes(self, _text, _pages):
                return [
                    {"bbox": [1, 2, 11, 12], "page": 1, "label": "vertical_text"},
                    {"bbox": [21, 2, 31, 12], "page": 2, "label": "vertical_text"},
                ]

        class Merger:
            def merge(self, boxes):
                return [
                    {"x": box["bbox"][0], "y": box["bbox"][1],
                     "w": 10, "h": 10, "page": box["page"]}
                    for box in boxes
                ]

        item = ReviewItem(
            "entry", ReviewMode.DICTIONARY_SLICES, "词条", 1,
            metadata={"text": "正文", "pages": [1, 2]},
        )
        result = match_entry(item, Mapper(), Merger())
        self.assertEqual(result.status, "matched")
        self.assertEqual(result.orientation, "vertical")
        self.assertEqual([segment.page for segment in result.segments], [1, 2])



    def test_export_worker_copies_confirmed_attached_images(self):
        from ocr.ocr_worker import ImageExportWorker

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image_dir = root / "imgs"
            output_dir = root / "output"
            image_dir.mkdir()
            output_dir.mkdir()
            attached = QImage(16, 12, QImage.Format.Format_RGB888)
            attached.fill(QColor("blue"))
            attached.save(str(image_dir / "figure.png"))
            source_path = root / "book.txt"
            source_path.write_text("<1>\nword", encoding="utf-8")
            map_path = root / "book_image_map.tsv"
            map_path.write_text(
                "page\tpdf_page\timage\tstatus\tentry_id\theadword\tlayout_caption\n"
                "1\t1\tfigure.png\tmatched\tentry\tword\tcaption\n",
                encoding="utf-8",
            )
            worker = ImageExportWorker([], {
                "_image_export_source_path": str(source_path),
                "image_review_map_path": str(map_path),
                "image_review_image_dir": str(image_dir),
                "ocr_json_path": str(root),
                "page_offset": 0,
            }, "json", str(root), "left")

            images = worker._copy_entry_images("entry", "word", str(output_dir))

            self.assertEqual(images, [{"path": "figure.png", "caption": "caption"}])
            self.assertTrue((output_dir / "figure.png").exists())

            images = worker._copy_entry_images(
                "entry", "word", str(output_dir), ("figure.png",)
            )
            self.assertEqual(images, [{"path": "figure_2.png", "caption": "caption"}])
            self.assertTrue((output_dir / "figure_2.png").exists())



if __name__ == "__main__":
    unittest.main()
