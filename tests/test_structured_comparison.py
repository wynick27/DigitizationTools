import json
import os
import tempfile
import unittest

from tools.diff_engine import DiffEngine
from tools.headword_scope import HeadwordScopeController, SCOPE_CURRENT_PAGE, SCOPE_GLOBAL
from tools.comparison_sources import (
    KIND_MDX_TEXT,
    KIND_PAGED_TEXT,
    PagedTextSource,
    detect_source_kind,
)
from tools.headword_extraction import extract_ocr_items
from tools.headword_matching import HeadwordProfile, extract_pages_headwords
from tools.headword_rules import NormalizationRule, language_profile, resolve_ocr_profile, resolve_side_profile
from tools.page_projection import PageProjectionService
from tools.structured_projection_controller import _ProjectionWorker
from tools.structured_sources import (
    INDEX_THRESHOLD_BYTES,
    IndexedJsonEntrySource,
    IndexedMdxTextSource,
    load_structured_source,
    should_build_index,
)


class RuleAndOCRTests(unittest.TestCase):
    def test_literal_replacement_and_language_presets(self):
        profile = HeadwordProfile(
            r"^(.*)$",
            1,
            filters=(NormalizationRule("(", "\uff08", mode="literal"),),
        )
        from tools.headword_matching import extract_page_headwords
        self.assertEqual(extract_page_headwords("a(b", profile).items[0].key, "a\uff08b")
        self.assertTrue(language_profile("japanese").extract_pattern)
        self.assertTrue(language_profile("english").extract_pattern)
        self.assertTrue(language_profile("french").extract_pattern)

    def test_project_side_and_ocr_override_hierarchy(self):
        config = {
            "headword_profile_default": {"extract_pattern": "^DEFAULT", "group": 0},
            "headword_profiles": {
                "left": {
                    "extract_pattern": "^LEFT",
                    "normalization_rules": [
                        {"pattern": "x", "replacement": "", "mode": "literal"}
                    ],
                }
            },
            "ocr_headword_profiles": {
                "engine:model": {"extract_pattern": "^OCR", "group": 0}
            },
        }
        side = resolve_side_profile(config, "left")
        ocr = resolve_ocr_profile(config, {"engine_id": "engine", "model": "model"}, side)
        self.assertEqual(side.extract_pattern, "^LEFT")
        self.assertEqual(ocr.extract_pattern, "^OCR")
        self.assertEqual(ocr.filters, side.filters)
    def test_ocr_prefers_paragraph_start_and_preserves_fine_bbox(self):
        profile = language_profile("english")
        items = [{
            "text": "alpha\nbodyword",
            "bbox": [0, 0, 100, 40],
            "granularity": "paragraph",
            "sub_items": [
                {"text": "alpha", "start": 0, "end": 5, "bbox": [1, 2, 20, 10]},
                {"text": "bodyword", "start": 6, "end": 14, "bbox": [1, 20, 50, 30]},
            ],
        }]
        result = extract_ocr_items(items, profile, page=3, source_id="engine:model")
        self.assertEqual([item.raw for item in result.items], ["alpha"])
        self.assertEqual(result.items[0].metadata["bbox"], (1.0, 2.0, 20.0, 10.0))

    def test_ocr_does_not_search_paragraph_middle_by_default(self):
        profile = HeadwordProfile(
            r"^(HEAD)$", 1, extraction_scope="paragraph", line_fallback=False
        )
        items = [{
            "text": "body\nHEAD",
            "granularity": "paragraph",
            "sub_items": [{"text": "body", "start": 0}, {"text": "HEAD", "start": 5}],
        }]
        self.assertFalse(extract_ocr_items(items, profile).items)


class UnifiedSourceTests(unittest.TestCase):
    def test_format_detection(self):
        with tempfile.TemporaryDirectory() as directory:
            paged = os.path.join(directory, "paged.txt")
            mdx = os.path.join(directory, "dictionary.txt")
            with open(paged, "w", encoding="utf-8") as stream:
                stream.write("<1>\ntext\n")
            with open(mdx, "w", encoding="utf-8") as stream:
                stream.write("word\nbody\n</>\n")
            self.assertEqual(detect_source_kind(paged), KIND_PAGED_TEXT)
            self.assertEqual(detect_source_kind(mdx), KIND_MDX_TEXT)

    def test_threshold_is_inclusive(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "sparse.bin")
            with open(path, "wb") as stream:
                stream.truncate(INDEX_THRESHOLD_BYTES - 1)
            self.assertFalse(should_build_index(path))
            with open(path, "r+b") as stream:
                stream.truncate(INDEX_THRESHOLD_BYTES)
            self.assertTrue(should_build_index(path))

    def test_forced_indexed_json_reads_and_rewrites_only_entry(self):
        profile = HeadwordProfile("", json_headword_field="headword", json_body_field="body")
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "entries.json")
            with open(path, "w", encoding="utf-8") as stream:
                json.dump({"meta": {"keep": 1}, "entries": [
                    {"headword": "a", "body": "old-a", "unknown": [1, 2]},
                    {"headword": "b", "body": "old-b", "unknown": [3]},
                ]}, stream)
            source = load_structured_source(path, profile, threshold=0)
            self.assertIsInstance(source, IndexedJsonEntrySource)
            self.assertEqual(source.get_body(1), "old-b")
            source.update_body(0, "new-a")
            source.save()
            with open(path, "r", encoding="utf-8") as stream:
                saved = json.load(stream)
            self.assertEqual(saved["meta"], {"keep": 1})
            self.assertEqual(saved["entries"][0]["body"], "new-a")
            self.assertEqual(saved["entries"][1]["body"], "old-b")

    def test_forced_indexed_mdx_folds_link_alias(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "sample.mdx.txt")
            with open(path, "w", encoding="utf-8", newline="\n") as stream:
                stream.write("main\nbody\n</>\nalias\n@@@LINK=main\n</>\n")
            source = load_structured_source(path, HeadwordProfile(""), threshold=0)
            self.assertIsInstance(source, IndexedMdxTextSource)
            self.assertEqual(len(source.entries), 1)
            self.assertEqual(source.entries[0].aliases, ["alias"])
            self.assertEqual(source.get_body(0), "body\n")
            with open(path, "rb") as stream:
                original = stream.read()
            alias_record = original[original.index(b"alias\n"):]
            source.update_body(0, "changed\n")
            source.save_source(path)
            with open(path, "rb") as stream:
                saved = stream.read()
            self.assertIn(b"changed\n</>\n", saved)
            self.assertTrue(saved.endswith(alias_record))

    def test_paged_source_round_trip(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "pages.txt")
            with open(path, "w", encoding="utf-8") as stream:
                stream.write("<1>\na\n<2>\nb\n")
            source = PagedTextSource(path)
            self.assertEqual(source.load(), {1: "a", 2: "b"})
            source.update_page(2, "changed")
            source.save()
            self.assertEqual(PagedTextSource(path).load()[2], "changed")


class PageProjectionTests(unittest.TestCase):
    def test_cross_page_projection_slices_reliably(self):
        anchor_profile = HeadwordProfile(r"^>([^ ]+)", 1)
        pages = {1: ">a first half", 2: "second half", 3: ">b next"}
        anchor = extract_pages_headwords(pages, anchor_profile)
        structured_profile = HeadwordProfile("", json_headword_field="headword", json_body_field="body")
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "entries.json")
            with open(path, "w", encoding="utf-8") as stream:
                json.dump({"entries": [{"headword": "a", "body": " first half\nsecond half"}]}, stream)
            structured = load_structured_source(path, structured_profile)
            service = PageProjectionService(minimum_alignment_ratio=0.3)
            first = service.project(1, pages, anchor, anchor_profile, structured, body_mode="plain")
            second = service.project(2, pages, anchor, anchor_profile, structured, body_mode="plain")
            self.assertIn("first half", first.text)
            self.assertIn("second half", second.text)
            self.assertFalse(first.fallback_full)

    def test_low_confidence_falls_back_to_complete_entry(self):
        anchor_profile = HeadwordProfile(r"^>([^ ]+)", 1)
        pages = {1: ">a unrelated", 2: "continuation", 3: ">b next"}
        anchor = extract_pages_headwords(pages, anchor_profile)
        structured_profile = HeadwordProfile("", json_headword_field="headword", json_body_field="body")
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "entries.json")
            with open(path, "w", encoding="utf-8") as stream:
                json.dump({"entries": [{"headword": "a", "body": "completely different definition"}]}, stream)
            structured = load_structured_source(path, structured_profile)
            result = PageProjectionService().project(
                2, pages, anchor, anchor_profile, structured, body_mode="plain"
            )
            self.assertEqual(result.text, "completely different definition")
            self.assertEqual(result.fallback_full, ("a",))


class ScopeAndDiffTests(unittest.TestCase):
    def test_scope_is_remembered_and_drafts_use_stable_ids(self):
        config = {}
        controller = HeadwordScopeController(config)
        self.assertEqual(controller.scope, SCOPE_CURRENT_PAGE)
        controller.set_scope(SCOPE_GLOBAL)
        self.assertEqual(config["headword_view_scope"], SCOPE_GLOBAL)
        item = extract_pages_headwords({1: ">a body"}, HeadwordProfile(r"^>([^ ]+)", 1)).items[0]
        controller.put_draft("left", item, "draft")
        self.assertEqual(controller.get_draft("left", item), "draft")

    def test_current_page_includes_continued_entry(self):
        profile = HeadwordProfile(r"^>([^ ]+)", 1)
        pages = {1: ">a first", 2: "continued", 3: ">b next"}
        result = extract_pages_headwords(pages, profile)
        selected = HeadwordScopeController.select_items(result, pages, 2)
        self.assertEqual([item.raw for item in selected.items], ["a"])

    def test_shared_diff_engine_maps_markup_and_reports_errors(self):
        result = DiffEngine().compare("<b>a</b>", "<i>b</i>", True, "html", "html")
        self.assertTrue(result.opcodes)
        self.assertNotEqual(result.ratio, 1.0)


class PersistentIndexTests(unittest.TestCase):
    def test_forced_index_is_written_and_reused(self):
        profile = HeadwordProfile("", json_headword_field="headword", json_body_field="body")
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "entries.json")
            with open(path, "w", encoding="utf-8") as stream:
                json.dump({"entries": [{"headword": "a", "body": "body"}]}, stream)
            first = load_structured_source(path, profile, threshold=0)
            self.assertTrue(os.path.exists(first.index_path))
            before = os.path.getmtime(first.index_path)
            second = load_structured_source(path, profile, threshold=0)
            self.assertEqual(second.get_body(0), "body")
            self.assertEqual(os.path.getmtime(second.index_path), before)

class StructuredProjectionWorkerTests(unittest.TestCase):
    def test_paged_to_json_projection_is_read_only(self):
        page_profile = HeadwordProfile(r"^>([^ ]+)", 1)
        json_profile = HeadwordProfile("", json_headword_field="headword", json_body_field="body")
        with tempfile.TemporaryDirectory() as directory:
            json_path = os.path.join(directory, "entries.json")
            with open(json_path, "w", encoding="utf-8") as stream:
                json.dump({"entries": [{"headword": "a", "body": "definition"}]}, stream)
            received = []
            worker = _ProjectionWorker(
                1, {"left": "pages.txt", "right": json_path},
                {"left": page_profile, "right": json_profile},
                {"left": {1: ">a body"}, "right": {}}, 1, (), "",
                {"left": "plain", "right": "plain"},
            )
            worker.ready.connect(lambda _request, payload: received.append(payload))
            worker.run()
            self.assertTrue(received[0]["readonly_right"])
            self.assertFalse(received[0]["readonly_left"])
            self.assertEqual(received[0]["right"].text, "definition")

    def test_two_structured_sources_need_ocr_for_current_page(self):
        profile = HeadwordProfile("", json_headword_field="headword", json_body_field="body")
        with tempfile.TemporaryDirectory() as directory:
            paths = {}
            for side in ("left", "right"):
                path = os.path.join(directory, side + ".json")
                with open(path, "w", encoding="utf-8") as stream:
                    json.dump({"entries": [{"headword": "a", "body": side}]}, stream)
                paths[side] = path
            received = []
            worker = _ProjectionWorker(
                2, paths, {"left": profile, "right": profile},
                {"left": {}, "right": {}}, 1, (), "",
                {"left": "plain", "right": "plain"},
            )
            worker.ready.connect(lambda _request, payload: received.append(payload))
            worker.run()
            self.assertEqual(received[0]["left"].text, "")
            self.assertTrue(received[0]["left"].reasons)
            self.assertTrue(received[0]["readonly_left"])
            self.assertTrue(received[0]["readonly_right"])

if __name__ == "__main__":
    unittest.main()