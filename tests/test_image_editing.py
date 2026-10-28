import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtGui import QColor, QPixmap
from PyQt6.QtWidgets import QApplication, QGraphicsScene, QGraphicsView, QMainWindow

from tools.image_review.models import CropSegment, ReviewMode
from tools.image_review.view import ImageReviewWorkspace
from tools.workspace_views import (
    IMAGE_EDITING,
    ImageEditExtensionFactory,
    WorkspaceViewManager,
    WorkspaceViewSpec,
)


class Canvas(QGraphicsView):
    def __init__(self):
        super().__init__()
        self.scene = QGraphicsScene(self)
        self.setScene(self.scene)
        self.setSceneRect(0, 0, 500, 800)
        self.last_ensure_visible = None

    def ensureVisible(self, *args):
        self.last_ensure_visible = args
        return super().ensureVisible(*args)


class ImageEditingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_markdown_workspace_loads_item_overlay_and_final_preview(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "book.md"
            source.write_text(
                '<1>\n<img src="imgs/img_in_image_box_10_20_60_80.jpg">\n',
                encoding="utf-8",
            )

            class Window(QMainWindow):
                def __init__(self, path):
                    super().__init__()
                    self.project_config = {
                        "text_path_left": str(path),
                        "text_path_right": "",
                        "markup_mode_left": "markdown",
                        "markup_mode_right": "plain",
                        "ocr_json_path": directory,
                        "page_offset": 0,
                        "export_dir": directory,
                    }
                    self.pages_left = {}
                    self.pages_right_text = {}
                    self.current_loaded_page = 1
                    self.canvas = Canvas()
                    self.workspace_view_manager = WorkspaceViewManager(self.canvas)
                    self.workspace_view_manager.register(WorkspaceViewSpec(
                        "edit", "图片", lambda: True, lambda: True,
                        frozenset((IMAGE_EDITING,)),
                    ))
                    self.workspace_view_manager.activate("edit")

                def get_current_right_text_path(self):
                    return ""

                def goto_page(self, page):
                    self.current_loaded_page = int(page)

                def get_page_pixmap(self, _page):
                    pixmap = QPixmap(200, 300)
                    pixmap.fill(QColor("white"))
                    return pixmap

            window = Window(source)
            view = ImageReviewWorkspace(
                window, ReviewMode.MARKDOWN_IMAGES, window
            )
            window.setCentralWidget(view)
            self.assertTrue(view.activate())
            self.assertEqual(view.item_list.count(), 1)
            self.assertEqual(
                len(window.workspace_view_manager.image_edit_extension.items), 1
            )
            self.assertTrue(view.preview.has_image())
            window.workspace_view_manager.shutdown()
    def test_geometry_commands_update_model_and_undo(self):
        canvas = Canvas()
        manager = WorkspaceViewManager(canvas, ImageEditExtensionFactory())
        manager.register(WorkspaceViewSpec(
            "normal", "普通", lambda: True, lambda: True, frozenset()
        ))
        manager.register(WorkspaceViewSpec(
            "edit", "图片", lambda: True, lambda: True, frozenset((IMAGE_EDITING,))
        ))
        self.assertTrue(manager.activate("edit"))
        extension = manager.image_edit_extension
        changes = []
        segment = CropSegment("segment", 1, (10, 20, 110, 220))
        extension.set_segments(
            [segment],
            lambda segment_id, bbox, final: changes.append((segment_id, bbox, final)),
        )

        extension.commit_geometry(
            "segment", (10, 20, 110, 220), (20, 30, 120, 230)
        )
        self.assertEqual(extension.items["segment"].bbox(), (20.0, 30.0, 120.0, 230.0))
        self.assertTrue(changes[-1][2])

        extension.undo_stack.undo()
        self.assertEqual(extension.items["segment"].bbox(), (10.0, 20.0, 110.0, 220.0))
        self.assertTrue(manager.activate("normal"))
        self.assertIsNone(manager.image_edit_extension)


    def test_dictionary_workspace_matches_current_page_and_previews_text_images(self):
        import json

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "book.txt"
            source.write_text(
                "<1>\nword\nbody\nother\nextra\n<2>\nnext\nsecond",
                encoding="utf-8",
            )
            (root / "page_1.json").write_text(json.dumps([
                [
                    [[0, 0], [120, 0], [120, 40], [0, 40]],
                    ["wordbody", 0.99],
                ],
                [
                    [[0, 50], [120, 50], [120, 90], [0, 90]],
                    ["otherextra", 0.99],
                ],
            ]), encoding="utf-8")
            (root / "page_2.json").write_text(json.dumps([
                [
                    [[0, 0], [120, 0], [120, 40], [0, 40]],
                    ["nextsecond", 0.99],
                ]
            ]), encoding="utf-8")
            image_dir = root / "imgs"
            image_dir.mkdir()
            figure = QPixmap(24, 18)
            figure.fill(QColor("blue"))
            figure.save(str(image_dir / "figure.png"))
            (root / "book_image_map.tsv").write_text(
                "page\tpdf_page\timage\tstatus\tentry_id\theadword\tlayout_caption\n"
                "1\t1\tfigure.png\tmatched\t\tword\tcaption\n",
                encoding="utf-8",
            )

            class Window(QMainWindow):
                def __init__(self):
                    super().__init__()
                    self.project_config = {
                        "text_path_left": str(source),
                        "text_path_right": "",
                        "regex_left": "^(word|other|next)",
                        "slice_bbox_display_mode": "page",
                        "regex_group_left": 1,
                        "markup_mode_left": "plain",
                        "ocr_json_path": str(root),
                        "page_offset": 0,
                        "export_dir": str(root),
                    }
                    self.pages_left = {
                        1: "word\nbody\nother\nextra",
                        2: "next\nsecond",
                    }
                    self.pages_right_text = {}
                    self.current_loaded_page = 1
                    self.current_ocr_data = []
                    self.canvas = Canvas()
                    self.workspace_view_manager = WorkspaceViewManager(self.canvas)
                    self.workspace_view_manager.register(WorkspaceViewSpec(
                        "edit", "image-text", lambda: True, lambda: True,
                        frozenset((IMAGE_EDITING,)),
                    ))
                    self.workspace_view_manager.activate("edit")

                def get_current_right_text_path(self):
                    return ""

                def load_ocr_json(self, page, info):
                    from ocr.ocr_engines import normalize_ocr_result

                    path = Path(info.get("path") or root / f"page_{page}.json")
                    return normalize_ocr_result(
                        json.loads(path.read_text(encoding="utf-8")),
                        info.get("engine_id", "paddleocr"),
                        {},
                    )

                def goto_page(self, page):
                    self.current_loaded_page = int(page)

                def get_page_pixmap(self, _page):
                    pixmap = QPixmap(200, 300)
                    pixmap.fill(QColor("white"))
                    return pixmap

            window = Window()
            view = ImageReviewWorkspace(
                window, ReviewMode.DICTIONARY_SLICES, window
            )
            window.setCentralWidget(view)
            self.assertTrue(view.activate())
            worker = view.match_worker
            if worker is not None:
                worker.wait(5000)
                self.app.processEvents()

            self.assertEqual(view.item_list.count(), 2)
            self.assertTrue(all(item.segments for item in view.items))
            preview_html = view.preview.toHtml()
            self.assertIn("word", preview_html)
            self.assertIn("caption", preview_html)
            self.assertIn("data:image/png;base64", preview_html)

            view.locate_item_on_canvas(view.item_list.item(0))
            self.assertIsNotNone(window.canvas.last_ensure_visible)

            other = next(item for item in view.items if item.label == "other")
            extension = window.workspace_view_manager.image_edit_extension
            extension.items[other.segments[0].segment_id].setSelected(True)
            self.app.processEvents()
            self.assertEqual(view.current_item_id, other.item_id)

            window.current_loaded_page = 2
            view.on_page_loaded(2)
            worker = view.match_worker
            if worker is not None:
                worker.wait(5000)
                self.app.processEvents()

            self.assertEqual(view.item_list.count(), 1)
            self.assertEqual(view.items[0].label, "next")
            self.assertNotIn("word", [item.label for item in view.items])
            self.assertIn("next", view.preview.toHtml())
            view.cancel_matching()
            window.workspace_view_manager.shutdown()


if __name__ == "__main__":
    unittest.main()
