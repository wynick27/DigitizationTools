import os
import tempfile
import unittest

from tools.entry_sources import JsonEntrySource, MdxEntrySource
from tools.headword_matching import (
    HeadwordFilterRule,
    HeadwordProfile,
    HeadwordProfileError,
    KIND_AMBIGUOUS,
    KIND_EXACT,
    KIND_FILTERED,
    KIND_FUZZY,
    HeadwordExtractionCache,
    HeadwordItem,
    compare_headword_items,
    extract_page_headwords,
    extract_pages_headwords,
    read_entry_body,
    replace_entry_body,
)


class HeadwordProfileTests(unittest.TestCase):
    def setUp(self):
        self.profile = HeadwordProfile(
            r"^▶(.+?)(?:\s{2}|$)",
            1,
            filters=(
                HeadwordFilterRule(r"[\^*⯅⬥]", "", "出版社标记"),
                HeadwordFilterRule(r"[⓪①②③④⑤⑥⑦⑧⑨]+$", "", "声调"),
            ),
        )

    def test_filters_special_markers_without_changing_raw_text(self):
        samples = [
            ("▶ア[^阿]  ", "ア[阿]"),
            ("▶あい【^藍】  ", "あい【藍】"),
            ("▶あいぎ【*問着】  ", "あいぎ【問着】"),
            ("▶あい【⯅間狂言】  ", "あい【間狂言】"),
            ("▶あいしょう【愛⬥誦】  ", "あいしょう【愛誦】"),
        ]
        for raw_line, expected_key in samples:
            with self.subTest(raw_line=raw_line):
                result = extract_page_headwords(raw_line, self.profile, 1)
                self.assertEqual(result.items[0].key, expected_key)
                self.assertIn("^" if "^" in raw_line else raw_line[raw_line.find("【") + 1], result.items[0].raw)
                self.assertTrue(result.items[0].filter_hits)

    def test_filter_order_is_observable(self):
        profile = HeadwordProfile(
            r"(.+)",
            1,
            filters=(
                HeadwordFilterRule("A", "B", "first"),
                HeadwordFilterRule("B", "", "second"),
            ),
        )
        item = extract_page_headwords("A", profile).items[0]
        self.assertEqual(item.key, "")
        self.assertEqual([hit.rule_name for hit in item.filter_hits], ["first", "second"])

    def test_invalid_regex_and_capture_group_report_errors(self):
        with self.assertRaises(HeadwordProfileError):
            extract_page_headwords("a", HeadwordProfile("("))
        with self.assertRaises(HeadwordProfileError):
            extract_page_headwords("a", HeadwordProfile("(a)", 2))

    def test_cache_reuses_unchanged_pages_and_invalidates_changed_page(self):
        cache = HeadwordExtractionCache()
        profile = HeadwordProfile(r"^(.*)", 1)
        first = cache.extract_pages("source", {1: "a\n", 2: "b\n"}, profile)
        second = cache.extract_pages("source", {1: "a\n", 2: "c\n"}, profile)
        self.assertEqual([item.key for item in first.items], ["a", "b"])
        self.assertEqual([item.key for item in second.items], ["a", "c"])
        self.assertEqual(len(cache._page_cache), 3)


class HeadwordMatchingTests(unittest.TestCase):
    @staticmethod
    def item(raw, key=None, order=0, aliases=()):
        return HeadwordItem(raw, key if key is not None else raw, 1, 0, len(raw), order, aliases=aliases)

    def test_empty_keys_are_diagnostic_only(self):
        rows = compare_headword_items(
            [self.item("empty", "")],
            [self.item("a", "a")],
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["right"], "a")
    def test_exact_and_filtered_equivalence(self):
        rows = compare_headword_items(
            [self.item("あい【^藍】", "あい【藍】")],
            [self.item("あい【藍】", "あい【藍】")],
        )
        self.assertEqual(rows[0]["kind"], KIND_FILTERED)
        self.assertTrue(rows[0]["sync_allowed"])

    def test_adjacent_duplicate_keys_are_ambiguous(self):
        rows = compare_headword_items(
            [self.item("a1", "a", 0), self.item("a2", "a", 1)],
            [self.item("a1", "a", 0), self.item("a2", "a", 1)],
        )
        self.assertEqual([row["kind"] for row in rows], [KIND_AMBIGUOUS, KIND_AMBIGUOUS])
        self.assertFalse(any(row["sync_allowed"] for row in rows))

    def test_duplicate_keys_with_unique_neighbors_are_disambiguated(self):
        left = [self.item("a", "a", 0), self.item("x", "x", 1), self.item("a", "a", 2)]
        right = [self.item("a", "a", 0), self.item("x", "x", 1), self.item("a", "a", 2)]
        rows = compare_headword_items(left, right)
        self.assertEqual([row["kind"] for row in rows], [KIND_EXACT] * 3)

    def test_unique_mdx_alias_matches_main_entry(self):
        left = [self.item("ア[亜]", "ア[亜]", aliases=("あ［亜］",))]
        right = [self.item("あ［亜］", "あ［亜］")]
        rows = compare_headword_items(left, right)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["kind"], KIND_FILTERED)

    def test_fuzzy_match_never_allows_automatic_sync(self):
        rows = compare_headword_items([self.item("あいきょう")], [self.item("あいきょぅ")])
        self.assertEqual(rows[0]["kind"], KIND_FUZZY)
        self.assertFalse(rows[0]["sync_allowed"])

    def test_cross_page_body_replacement_keeps_target_pages(self):
        profile = HeadwordProfile(r"^▶([^ ]+)", 1)
        pages = {1: "▶a body-one", 2: "continued", 3: "▶b next"}
        result = extract_pages_headwords(pages, profile)
        self.assertEqual(read_entry_body(result.items, result.items[0], pages), " body-one\ncontinued")
        changed = replace_entry_body(
            result.items, result.items[0], pages, " replacement first\nreplacement second\n"
        )
        self.assertEqual(changed, {1, 2})
        self.assertTrue(pages[3].endswith("▶b next"))
        self.assertEqual(set(pages), {1, 2, 3})


class StructuredSourceTests(unittest.TestCase):
    def test_json_mapping_auto_detection_and_save(self):
        profile = HeadwordProfile("", json_headword_field="", json_body_field="")
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "entries.json")
            with open(path, "w", encoding="utf-8") as stream:
                stream.write('{"entries":[{"headword":"あ","body":"old","aliases":["ア"]}]}')
            source = JsonEntrySource(path, profile)
            source.load()
            self.assertEqual(source.entries[0].headword, "あ")
            source.update_body(0, "new")
            source.save()
            reopened = JsonEntrySource(path, profile)
            reopened.load()
            self.assertEqual(reopened.entries[0].body, "new")

    def test_mdx_links_are_folded_into_main_entry(self):
        profile = HeadwordProfile("")
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "sample.txt")
            with open(path, "w", encoding="utf-8", newline="\n") as stream:
                stream.write("あ［亜］\n<body>main</body>\n</>\n")
                stream.write("あ\n@@@LINK=あ［亜］\n</>\n")
                stream.write("ア[亜]\n@@@LINK=あ［亜］\n</>\n")
            source = MdxEntrySource(path, profile)
            source.load()
            self.assertEqual(len(source.entries), 1)
            self.assertEqual(source.entries[0].aliases, ["あ", "ア[亜]"])


if __name__ == "__main__":
    unittest.main()
