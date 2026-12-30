import gzip
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
import zipfile

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).resolve().parents[1])]
import build_pair as P  # noqa: E402
from language import load  # noqa: E402
from read_pack import Pack  # noqa: E402

ENDINGS = {"singular": ["a", "y", "ě", "u", "ou", "ě", "o"], "plural": ["y", "", "ám", "y", "ami", "ách", "y"]}


def noun(word, gloss="x", table=True):
    forms = [{"form": word[:-1] + ending, "tags": [case, number]}
             for number, endings in ENDINGS.items() for case, ending in zip(P.CASES, endings)] if table else []
    return {"word": word, "pos": "noun", "tags": ["feminine"], "senses": [{"glosses": [gloss]}], "forms": forms}


def form(word, gloss, *targets):
    return {"word": word, "pos": "noun", "senses": [{"glosses": [gloss], "form_of": [{"word": x} for x in targets]}]}


class PairTest(unittest.TestCase):
    def pack(self, own, english=()):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        folder = Path(folder.name)
        with zipfile.ZipFile(folder / "in.zip", "w") as archive:
            for edition, records in (("cs", own), ("en", english)):
                archive.writestr(edition + ".jsonl.gz", gzip.compress("".join(json.dumps(x) + "\n" for x in records).encode()))
        self.stats = P.build(folder / "in.zip", load("cs"), folder / "out.sqlite", folder)
        pack = Pack(folder / "out.sqlite")
        self.addCleanup(pack.db.close)
        return pack

    def bases(self, pack, word):
        row = pack.db.execute("SELECT lemmas FROM surface WHERE form=?", (word,)).fetchone()
        return [word[:ord(x[0]) - 0x21] + x[1:] for x in row[0].split("\n")] if row else []

    def test_editions_stay_apart_and_letters_are_told_apart(self):
        pack = self.pack([noun("věž"), noun("véž")], [noun("věž", "tower")])
        found = list(pack.lookup("věž"))
        self.assertEqual([("cs", "x"), ("en", "tower")], [(x["edition"], x["record"]["senses"][0]["definition"]) for x in found])
        self.assertEqual(1, len(list(pack.lookup("véž"))))
        self.assertEqual([], list(pack.lookup("vež")))

    def test_form_page_that_repeats_the_table_is_left_out(self):
        pack = self.pack([noun("žena"), form("ženami", "instrumentál plurálu substantiva žena", "žena")])
        self.assertEqual([], list(pack.lookup("ženami")))
        self.assertEqual(["žena"], self.bases(pack, "ženami"))

    def test_form_page_with_something_new_becomes_an_analysis(self):
        pack = self.pack([noun("žena"), form("ženama", "instrumentál množného čísla podstatného jména žena"),
                          form("lipou", "instrumentál singuláru substantiva lipa", "lipa")])
        entry, = pack.lookup("ženama")
        self.assertEqual([{"target": "žena", "tags": ["instrumental", "plural"]}], entry["record"]["analyses"])
        self.assertNotIn("senses", entry["record"])
        # The base word has no page, so the text stays.
        self.assertIn("senses", next(pack.lookup("lipou"))["record"])

    def test_definition_marked_as_a_form_stays_a_definition(self):
        pack = self.pack([form("admirál", "druh motýla", "babočka admirál")])
        self.assertEqual("druh motýla", next(pack.lookup("admirál"))["record"]["senses"][0]["definition"])

    def test_list_of_expressions_is_not_a_definition(self):
        phrase = form("žena", "žena v domácnosti", "žena v domácnosti") | {"pos": "phrase"}
        entry, = self.pack([noun("žena"), phrase]).lookup("žena")
        self.assertEqual(["žena v domácnosti"], entry["record"]["expressions"])
        self.assertEqual(1, len(entry["record"]["senses"]))

    def test_missing_table_comes_from_the_other_edition(self):
        pack = self.pack([noun("žena", table=False)], [noun("žena", "woman")])
        entry = next(pack.lookup("žena"))
        self.assertEqual("en", entry["record"]["forms_from"])
        self.assertEqual(14, len(entry["record"]["forms"]))

    def test_analogy_needs_many_equal_words_and_is_marked(self):
        teachers = [noun(a + b + "ena") for a in "bdlmnprstv" for b in "aeio"]
        pack = self.pack([*teachers, noun("žena", table=False)], teachers)
        entry, = pack.lookup("žena")
        self.assertEqual(14, len(entry["added_forms"]))
        self.assertTrue(all(x["generated"] for x in entry["added_forms"]))
        self.assertEqual(["žena"], self.bases(pack, "ženám"))
        self.assertEqual([], next(self.pack([noun("žena", table=False)]).lookup("žena"))["added_forms"])

    def test_two_forms_in_one_cell(self):
        rows = P.forms_of({"forms": [{"form": "dni, dny*", "tags": ["plural", "nominative"]}, {"form": "—", "tags": ["genitive"]}]})
        self.assertEqual(["dni", "dny"], [x["form"] for x in rows])

    def test_notes_and_missing_number(self):
        rows = P.forms_of({"word": "mladý", "pos": "adj", "forms": [
            {"form": "mladé", "tags": ["inanimate", "nominative"]}, {"form": "mladej", "tags": ["nominative", "singular"], "raw_tags": ["v obecném jazyce"]},
            {"form": "mladý", "tags": ["positive"]}]}, load("cs")["usage"])
        self.assertEqual([["inanimate", "nominative", "plural", "masculine"], ["nominative", "singular", "colloquial"]], [x["tags"] for x in rows])

    def test_joined_accusative_plural(self):
        rows = P.forms_of({"word": "mladý", "pos": "adj", "forms": [
            {"form": "mladí", "tags": ["animate", "masculine", "nominative", "plural"]},
            {"form": "mladé", "tags": ["accusative", "feminine", "plural"]}, {"form": "mladá", "tags": ["accusative", "neuter", "plural"]}]})
        self.assertEqual([True, True, False], ["masculine" in x["tags"] for x in rows])

    def test_corrections_change_the_exact_form_only(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "fixes.csv").write_text("edition,title,pos,tags,source_form,corrected_form,reported\n"
                                                    "cs,Hus,noun,singular vocative,Husu,Huse,\ncs,Hus,noun,singular dative,,Husovi,\n")
            fixes = P.Corrections(folder, fill=True)
        record = {"forms": [{"form": "Husu", "tags": ["vocative", "singular"]}, {"form": "Husu", "tags": ["locative", "singular"]}]}
        fixes.apply("cs", "Hus", "noun", record)
        self.assertEqual(["Huse", "Husu", "Husovi"], [x["form"] for x in record["forms"]])


if __name__ == "__main__":
    unittest.main()
