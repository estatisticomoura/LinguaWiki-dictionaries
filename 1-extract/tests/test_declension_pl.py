import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import test_verbs_pl as fixtures
from test_verbs_pl import lemma, inflected
import unittest


class DeclensionTest(unittest.TestCase):
    setUp = fixtures.MorphologyTest.setUp
    execute = fixtures.MorphologyTest.execute
    def test_noun_same_spelling_cell_restored_only_from_table(self):
        primary = [lemma("pies", [("psa", "genitive singular"),
                                  ("psy", "nominative plural")], pos="noun")]
        secondary = [lemma("pies", [("pies", "nominative singular"),
                                    ("psu", "dative singular"),
                                    ("psa", "genitive singular")], pos="noun")]
        rows, audit, result = self.execute(primary, secondary)
        self.assertIn({"form": "pies", "tags": ["nominative", "singular"]}, rows[0]["forms"])
        self.assertNotIn("psu", [f["form"] for f in rows[0]["forms"]])
        self.assertEqual(1, result["nominal_counts"]["identity_cells_restored"])

    def test_adjective_syncretism_and_animacy_preserved(self):
        primary = [lemma("dobry", [("dobrego", "masculine singular genitive animate inanimate"),
                                   ("dobrych", "masculine nonvirile plural genitive")], pos="adj")]
        secondary = [lemma("dobry", [("dobrego", "masculine singular genitive"),
                                    ("dobrych", "virile nonvirile plural genitive")], pos="adj")]
        rows, _, report = self.execute(primary, secondary)
        self.assertEqual(primary, rows)
        self.assertEqual(0, report["nominal_counts"]["incomplete_after"])

    def test_nominal_unique_evidence_completes_missing_case(self):
        primary = [lemma("kot", [("kotu", "singular")], pos="noun")]
        secondary = [inflected("kotu", "kot", "dative singular", pos="noun")]
        rows, audit, report = self.execute(primary, secondary)
        self.assertIn("dative", rows[0]["forms"][0]["tags"])
        self.assertEqual(1, report["nominal_counts"]["enriched"])

    def test_nominal_class_mismatch_never_enriched(self):
        primary = [lemma("kot", [("kotu", "singular")], pos="noun")]
        rows, _, result = self.execute(primary, [inflected("kotu", "kot", "dative singular", pos="adj")])
        self.assertEqual(primary, rows)
        self.assertEqual(1, result["nominal_counts"]["incomplete_after"])

    def test_nominal_ambiguity_does_not_guess(self):
        primary = [lemma("kot", [("kota", "singular")], pos="noun")]
        secondary = [inflected("kota", "kot", "genitive singular", pos="noun"),
                     inflected("kota", "kot", "accusative singular", pos="noun")]
        rows, audit, report = self.execute(primary, secondary)
        self.assertEqual(primary, rows)
        self.assertEqual("ambiguous_analysis", audit[0]["status"])

    def test_identity_not_added_when_no_table(self):
        primary = [lemma("pies", [], pos="noun")]
        secondary = [lemma("pies", [("pies", "nominative singular")], pos="noun")]
        rows, _, report = self.execute(primary, secondary)
        self.assertEqual(primary, rows)
        self.assertEqual(1, report["nominal_counts"]["lemmas_without_case_table"])

    def test_existing_case_not_overwritten_by_identity(self):
        primary = [lemma("dom", [("domu", "locative singular")], pos="noun")]
        secondary = [lemma("dom", [("dom", "locative singular")], pos="noun")]
        rows, _, report = self.execute(primary, secondary)
        self.assertEqual(primary, rows)

