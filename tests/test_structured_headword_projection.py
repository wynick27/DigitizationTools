import unittest
from dataclasses import replace

from tools.headword_rules import HeadwordProfile, NormalizationRule
from tools.structured_sources import MdxEntrySource, StructuredEntry
from tools.headword_matching import HeadwordItem, compare_headword_items, KIND_EXACT, KIND_AMBIGUOUS


class StructuredHeadwordTests(unittest.TestCase):
    def item(self, key, order, aliases=()):
        return HeadwordItem(key, key, None, None, None, order, aliases=aliases)

    def test_structured_matching_ignores_record_order(self):
        left = [self.item(key, index) for index, key in enumerate(("alpha", "beta", "gamma"))]
        right = [self.item(key, index) for index, key in enumerate(("gamma", "beta", "alpha"))]
        rows = compare_headword_items(left, right, order_independent=True)
        self.assertEqual([row["kind"] for row in rows], [KIND_EXACT] * 3)
        self.assertEqual([row["right_item"].order for row in rows], [2, 1, 0])

    def test_shared_alias_is_ambiguous_and_never_syncable(self):
        left = [self.item("alias", 0)]
        right = [self.item("one", 0, ("alias",)), self.item("two", 1, ("alias",))]
        rows = compare_headword_items(left, right, order_independent=True)
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(row["kind"] == KIND_AMBIGUOUS for row in rows))
        self.assertFalse(any(row["sync_allowed"] for row in rows))

    def source(self, profile):
        source = MdxEntrySource("unused.mdx", profile)
        source.entries = [StructuredEntry("[alpha]", "body", ["[alias]"], 0, None, "0")]
        return source

    def test_extraction_is_opt_in_but_normalization_applies_to_aliases(self):
        profile = HeadwordProfile(
            "[", filters=(NormalizationRule(r"[\[\]]", ""),)
        )
        index = self.source(profile).headword_key_index()
        self.assertEqual(set(index), {"alpha", "alias"})
        self.assertIs(index["alpha"][0], index["alias"][0])

    def test_explicit_extraction_and_profile_roundtrip(self):
        profile = HeadwordProfile(r"^\[(.*?)\]", 1, structured_extraction=True)
        restored = HeadwordProfile.from_dict(profile.to_dict())
        self.assertEqual(restored, profile)
        self.assertEqual(set(self.source(restored).headword_key_index()), {"alpha", "alias"})
        empty = replace(profile, extract_pattern=r"^([a-z]*?)", group=0)
        self.assertFalse(self.source(empty).headword_key_index())


if __name__ == "__main__":
    unittest.main()
