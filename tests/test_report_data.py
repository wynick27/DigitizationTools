import json
import tempfile
import unittest
from pathlib import Path

from tools.report_data import (
    load_report_file,
    normalize_report_row,
    parse_page_ranges,
    write_tool_report,
)


class ReportDataTests(unittest.TestCase):
    def test_normalizes_common_report_columns(self):
        row = normalize_report_row(
            {
                "classification": "minor_marker",
                "page": "185",
                "line": "1234",
                "txt_head": "うすちゃ【薄茶】",
                "old": "old text",
            },
            "minor.tsv",
            2,
        )
        self.assertEqual(row["issue_type"], "minor_marker")
        self.assertEqual(row["page"], 185)
        self.assertEqual(row["headword"], "うすちゃ【薄茶】")
        self.assertIn("old text", row["search_candidates"])

    def test_tool_report_round_trip_preserves_original_source(self):
        row = normalize_report_row(
            {"status": "unmatched", "page": 10, "txt_head": "で"},
            "example.tsv",
            7,
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "unified.json"
            write_tool_report(path, [row])
            payload = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(payload["format"], "digitization-tools-report")
            loaded = load_report_file(path)
        self.assertEqual(loaded[0]["source_file"], "example.tsv")
        self.assertEqual(loaded[0]["source_row"], 7)

    def test_example_candidate_precedes_headword(self):
        row = normalize_report_row(
            {
                "status": "probable_match",
                "page": 1,
                "txt_head": "ア",
                "json_example": "亜硫酸[0]",
                "best_txt_candidate": "亜流酸[0]",
            },
            "example_match_report.tsv",
            2,
        )
        self.assertEqual(row["search_candidates"][0], "亜流酸[0]")
        self.assertEqual(row["search_candidates"][-1], "ア")

    def test_page_ranges(self):
        self.assertEqual(parse_page_ranges("3-5, 9"), {3, 4, 5, 9})
        self.assertIsNone(parse_page_ranges(""))


if __name__ == "__main__":
    unittest.main()
