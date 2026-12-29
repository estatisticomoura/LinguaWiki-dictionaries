from __future__ import annotations

import gzip
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
from polish_morphology import run, compatible, grammar, missing
from build_dictionary_pack import file_checksum
from kaikki_pipeline import catalog


def lemma(word, forms, definition="polska definicja", pos="verb", lang="pl"):
    return {"word": word, "lang_code": lang, "pos": pos,
            "senses": [{"glosses": [definition]}],
            "forms": [{"form": s, "tags": t.split()} for s, t in forms]}


def inflected(word, target, tags, gloss="polska forma", pos="verb", lang="pl"):
    return {"word": word, "lang_code": lang, "pos": pos,
            "senses": [{"glosses": [gloss], "form_of": [{"word": target}],
                        "tags": tags.split()}]}


def write(path, rows):
    with (gzip.open(path, "wt", encoding="utf-8") if path.suffix == ".gz"
          else path.open("w", encoding="utf-8")) as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def read(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


class MorphologyTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.primary = self.root / "pl.jsonl.gz"
        self.secondary = self.root / "en.jsonl.gz"
        self.out = self.root / "out.jsonl"
        self.audit = self.root / "audit.jsonl"
        self.report = self.root / "report.json"

    def execute(self, primary, secondary):
        write(self.primary, primary)
        write(self.secondary, secondary)
        result = run(self.primary, self.secondary, self.out, self.audit, self.report)
        return read(self.out), read(self.audit), result

    def test_actual_source_shapes_gender_recovery_and_pack_build(self):
        # Minimal transcription of observed fields, not full source dumps:
        # https://kaikki.org/plwiktionary/j%C4%99zyk%20polski/meaning/b/by/by%C4%87.html
        # https://kaikki.org/dictionary/Polish/meaning/b/by/by%C5%82em.html
        # https://kaikki.org/dictionary/Polish/meaning/b/by/by%C5%82am.html
        # https://kaikki.org/dictionary/Polish/meaning/b/by/by%C5%82o.html
        primary = [lemma("być", [("byłem", "singular first-person past"),
                                  ("byłam", "singular first-person past"),
                                  ("było", "singular third-person past")]),
                   inflected("byłam", "być", "past person", "1. lp ż czasownika być"),
                   lemma("foreign", [], lang="en")]
        secondary = [
            inflected("byłem", "być", "first-person form-of indicative masculine past singular", "English sentinel"),
            inflected("byłam", "być", "feminine first-person form-of indicative past singular", "English sentinel"),
            {"word": "było", "lang_code": "pl", "pos": "verb",
             "senses": [{"glosses": ["it was (third-person singular neuter past of być)"],
                         "links": [["third-person", "Appendix:Glossary#third_person"],
                                   ["singular", "Appendix:Glossary#singular_number"],
                                   ["neuter", "Appendix:Glossary#gender"],
                                   ["past", "Appendix:Glossary#past_tense"],
                                   ["być", "być#Polish"]]}]}]
        rows, audit, report = self.execute(primary, secondary)
        self.assertEqual(2, len(rows))
        self.assertEqual(0, report["counts"]["incomplete_after"])
        self.assertEqual(4, report["counts"]["incomplete_before"])
        self.assertEqual(4, report["counts"]["enriched"])
        for form, gender in zip(rows[0]["forms"], ["masculine", "feminine", "neuter"]):
            self.assertIn(gender, form["tags"])
        self.assertIn("feminine", rows[1]["senses"][0]["tags"])
        self.assertEqual(primary[1]["senses"][0]["glosses"], rows[1]["senses"][0]["glosses"])
        self.assertNotIn("English sentinel", self.out.read_text())
        self.assertIn("en:gloss_links", audit[2]["sources"])
        self.assertIn("pl:gloss", audit[3]["sources"])
        self.assertEqual(report["output_sha256"], file_checksum(self.out))
        self.assertFalse(report["release_ready"])
        dbpath = self.root / "sample.sqlite"
        manifest = self.root / "sample.json"
        subprocess.run([sys.executable, str(TOOLS / "build_dictionary_pack.py"),
                        str(self.out), str(dbpath), "--manifest", str(manifest),
                        "--morphology-report", str(self.report), "--edition", "pl", "--language", "pl",
                        "--definition-language", "pl", "--pack-id", "pl-pl",
                        "--skip-vacuum"], check=True, stdout=subprocess.DEVNULL)
        meta = json.loads(manifest.read_text())
        self.assertEqual(report, meta["experimentalMorphology"])
        self.assertIn("English Wiktionary contributors", meta["attribution"])
        self.assertEqual(report["primary"]["sha256"], meta["source"]["sha256"])
        with self.assertRaises(ValueError):
            catalog([manifest], self.root / "catalog.json")
        with sqlite3.connect(dbpath) as db:
            self.assertEqual("true", db.execute("SELECT value FROM meta WHERE key='experimental_morphology'").fetchone()[0])
            found = db.execute("SELECT surface,tags_json FROM forms").fetchall()
            self.assertTrue(any(s == "było" and "neuter" in json.loads(t) for s, t in found))
            self.assertEqual("ok", db.execute("PRAGMA integrity_check").fetchone()[0])
            self.assertNotIn("English sentinel", str(db.execute("SELECT definition FROM senses").fetchall()))

    def test_wrong_lemma_pos_language_and_diacritics_are_not_matched(self):
        primary = [lemma("być", [("byłam", "singular first-person past")])]
        secondary = [inflected("byłam", "other", "feminine first-person past singular"),
                     inflected("byłam", "być", "feminine first-person past singular", pos="noun"),
                     inflected("byłam", "być", "feminine first-person past singular", lang="en"),
                     inflected("bylam", "być", "feminine first-person past singular")]
        rows, audit, report = self.execute(primary, secondary)
        self.assertEqual(primary, rows)
        self.assertEqual("unresolved", audit[0]["status"])

    def test_conflict_is_not_overwritten(self):
        primary = [lemma("być", [("byłam", "singular first-person past masculine")])]
        secondary = [inflected("byłam", "być", "feminine first-person past singular")]
        rows, audit, _ = self.execute(primary, secondary)
        self.assertEqual(primary, rows)
        self.assertEqual("conflict", audit[0]["status"])

    def test_ambiguous_gender_is_not_guessed(self):
        primary = [lemma("być", [("byłam", "singular first-person past")])]
        secondary = [inflected("byłam", "być", "feminine first-person past singular"),
                     inflected("byłam", "być", "masculine first-person past singular")]
        rows, audit, _ = self.execute(primary, secondary)
        self.assertEqual(primary, rows)
        self.assertEqual("ambiguous_analysis", audit[0]["status"])

    def test_homographs_not_combined(self):
        primary = [lemma("być", [("byłam", "singular first-person past")]),
                   lemma("być", [], "inne znaczenie")]
        rows, audit, _ = self.execute(primary, [inflected("byłam", "być", "feminine first-person past singular")])
        self.assertEqual(primary, rows)
        self.assertEqual("ambiguous_lemma", audit[0]["status"])

    def test_nonfinite_and_present_do_not_require_gender(self):
        primary = [lemma("być", [("być", "infinitive"), ("jestem", "first-person singular present")])]
        rows, audit, report = self.execute(primary, [])
        self.assertEqual(primary, rows)
        self.assertEqual(1, report["counts"]["outside_scope"])
        self.assertEqual(0, report["counts"]["incomplete_after"])

    def test_more_complete_candidate_can_subsume_partial_candidate(self):
        primary = [lemma("robić", [("robiłam", "singular first-person past")])]
        secondary = [lemma("robić", [("robiłam", "feminine past singular")]),
                     inflected("robiłam", "robić", "feminine first-person past singular")]
        rows, audit, _ = self.execute(primary, secondary)
        self.assertIn("feminine", rows[0]["forms"][0]["tags"])
        self.assertEqual("enriched", audit[0]["status"])

    def test_english_gloss_requires_matching_lemma_link(self):
        primary = [lemma("być", [("było", "third-person singular past")])]
        secondary = [{"word": "było", "pos": "verb", "lang_code": "pl",
                      "senses": [{"glosses": ["it was (third-person singular neuter past of być)"],
                                  "links": [["być", "wrong#Polish"]]}]}]
        rows, audit, _ = self.execute(primary, secondary)
        self.assertEqual(primary, rows)
        self.assertEqual("unresolved", audit[0]["status"])

    def test_only_existing_primary_records_and_forms_emitted(self):
        primary = [lemma("być", [("byłam", "singular first-person past")])]
        secondary = [inflected("byłam", "być", "feminine first-person past singular"),
                     inflected("nowa", "być", "feminine first-person past singular"),
                     lemma("nowe", [], "English sentinel")]
        rows, _, _ = self.execute(primary, secondary)
        self.assertEqual(["być"], [x["word"] for x in rows])
        self.assertEqual(["byłam"], [x["form"] for x in rows[0]["forms"]])

    def test_plural_virility_is_not_conflated_with_singular_gender(self):
        primary = [lemma("robić", [("robiliśmy", "first-person plural past"),
                                   ("robiłyśmy", "first-person plural past")])]
        secondary = [lemma("robić", [("robiliśmy", "past plural virile"),
                                     ("robiłyśmy", "past plural nonvirile")])]
        rows, _, report = self.execute(primary, secondary)
        self.assertIn("virile", rows[0]["forms"][0]["tags"])
        self.assertIn("nonvirile", rows[0]["forms"][1]["tags"])
        self.assertEqual(0, report["counts"]["incomplete_after"])

    def test_partial_candidate_is_not_reported_as_complete(self):
        primary = [lemma("robić", [("robiłam", "past singular")])]
        secondary = [lemma("robić", [("robiłam", "past singular feminine")])]
        rows, audit, report = self.execute(primary, secondary)
        self.assertIn("feminine", rows[0]["forms"][0]["tags"])
        self.assertEqual(["person"], audit[0]["missing_after"])
        self.assertEqual(1, report["counts"]["incomplete_after"])

    def test_competing_nonfinite_reading_is_not_discarded(self):
        primary = [lemma("robić", [("robi", "")])]
        secondary = [lemma("robić", [("robi", "present singular third-person"),
                                     ("robi", "participle")])]
        rows, audit, _ = self.execute(primary, secondary)
        self.assertEqual(primary, rows)
        self.assertEqual("ambiguous_analysis", audit[0]["status"])

    def test_mismatched_report_cannot_build(self):
        self.execute([], [])
        self.out.write_text("changed input", encoding="utf-8")
        result = subprocess.run([sys.executable, str(TOOLS / "build_dictionary_pack.py"),
                                 str(self.out), str(self.root / "bad.sqlite"),
                                 "--edition", "pl", "--language", "pl", "--definition-language", "pl",
                                 "--morphology-report", str(self.report)], capture_output=True)
        self.assertNotEqual(0, result.returncode)
        self.assertFalse((self.root / "bad.sqlite").exists())

    def test_output_overwrite_is_refused(self):
        self.execute([], [])
        with self.assertRaises(FileExistsError):
            run(self.primary, self.secondary, self.out, self.audit, self.report)

    def test_incompatible_gender_number_and_impersonal_person(self):
        self.assertFalse(compatible(grammar(["singular"]), grammar(["virile"])))
        self.assertFalse(compatible(grammar(["impersonal"]), grammar(["first-person"])))
        self.assertEqual([], missing(grammar(["past", "impersonal"])))


if __name__ == "__main__":
    unittest.main()
