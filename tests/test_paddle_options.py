import json
import unittest
from unittest.mock import Mock, patch

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication
from ocr.paddle_options import DEFAULT_MODEL, build_optional_payload, validate_options
from ocr.ocr_worker import OCRWorker, V2_MODELS
from tools.paddle_options_ui import PaddleOptionsWidget


class PaddleOptionsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_model_migration_does_not_modify_callers_config(self):
        config = {"ocr_api_model": "PaddleOCR-VL-1.5"}
        worker = OCRWorker("single", [1], {}, config)
        self.assertEqual(worker.global_config["ocr_api_model"], DEFAULT_MODEL)
        self.assertEqual(config["ocr_api_model"], "PaddleOCR-VL-1.5")
        self.assertNotIn("PaddleOCR-VL-1.5", V2_MODELS)
        self.assertIn("PaddleOCR-VL-1.6", V2_MODELS)

    def test_optional_defaults_and_model_isolation(self):
        config = {"useLayoutDeform": False, "temperature": 0, "minPixels": None,
                  "returnMarkdownImages": False, "unrelated": "ignored"}
        payload = build_optional_payload(config, DEFAULT_MODEL)
        self.assertIs(payload["useLayoutDeform"], False)
        self.assertEqual(payload["temperature"], 0)
        self.assertNotIn("minPixels", payload)
        self.assertNotIn("unrelated", payload)
        self.assertEqual(len(build_optional_payload(config, "PP-OCRv5")), 3)

    def test_validation(self):
        for value in ({"minPixels": 100, "maxPixels": 10},
                      {"maxNewTokens": 0}, {"temperature": float("nan")},
                      {"layoutThreshold": {"text": 2}},
                      {"useLayoutDeform": True, "useLayoutDetection": False},
                      {"outputFormats": ["pdf"]}):
            with self.assertRaises(ValueError):
                validate_options(value)
        validate_options({"layoutThreshold": {"text": 0.5},
                          "layoutUnclipRatio": [1.1, 1.2],
                          "layoutMergeBboxesMode": {"text": "small"},
                          "outputFormats": ["docx"]})

    def test_ui_round_trip_and_invalid_edit(self):
        config = {"layoutDeformConfThresh": 0.9, "useLayoutDeform": True,
                  "layoutShapeMode": "quad", "markdownIgnoreLabels": ["header"]}
        widget = PaddleOptionsWidget(config)
        result = widget.values()
        for key, value in config.items():
            self.assertEqual(result[key], value)
        self.assertIsNone(result["visualize"])
        changed = []
        widget.changed.connect(lambda: changed.append(True))
        widget.controls["visualize"].setCheckState(Qt.CheckState.Checked)
        self.assertTrue(changed)
        widget.controls["minPixels"].setText("-1")
        with self.assertRaises(ValueError):
            widget.values()
        self.assertTrue(widget.error.text())
        widget.deleteLater()

    def test_async_request_contains_typed_options(self):
        config = {"ocr_engines": {"paddleocr": {"useLayoutDeform": True,
                  "layoutDeformMinRoll": 2.0, "layoutSplitFormula": True,
                  "returnMarkdownImages": True, "layoutShapeMode": "quad"}}}
        worker = OCRWorker("single", [1], {}, config)
        response = Mock(status_code=400, text="test stops before polling")
        with patch("ocr.ocr_worker.requests.post", return_value=response) as post:
            with self.assertRaises(Exception):
                worker._run_v2_remote(b"image", "test-token", DEFAULT_MODEL, 1)
        data = post.call_args.kwargs["data"]
        self.assertEqual(data["model"], DEFAULT_MODEL)
        payload = json.loads(data["optionalPayload"])
        self.assertIs(payload["layoutSplitFormula"], True)
        self.assertEqual(payload["layoutDeformMinRoll"], 2.0)


if __name__ == "__main__":
    unittest.main()
