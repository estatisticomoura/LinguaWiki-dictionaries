import gzip
import json
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).resolve().parents[1])]
import build_latin as L  # noqa: E402
from language import load  # noqa: E402
from read_pack import Pack  # noqa: E402

OLD = """<entryFree id="n1" type="main" key="Juno"><orth extent="full" lang="la">Jūno</orth>, ōnis, <gen>f.</gen>,
<sense id="n1.0" n="I" level="1"><hi rend="ital">the goddess</hi></sense></entryFree>
<entryFree id="n2" type="main" key="xyzo"><orth extent="full" lang="la">xȳzo</orth>, 1, <pos>v. a.</pos>, <hi rend="ital">to test.</hi></entryFree>"""


class LatinTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        folder = Path(folder.name)
        records = [
            {"word": "Iuno", "pos": "name", "senses": [{"glosses": ["Juno"]}], "forms": []},
            {"word": "amo", "pos": "verb", "senses": [{"glosses": ["to love"]}], "forms": [
                {"form": "amō", "tags": ["canonical"]},
                {"form": "amāvī", "source": "conjugation", "tags": ["active", "first-person", "indicative", "perfect", "singular"]}]},
        ]
        pages = [["amasset", "{{head|la|verb form|head=amāsset}}\n# {{infl of|la|amō||3|s|plup|actv|subj}}"]]
        with zipfile.ZipFile(folder / "in.zip", "w") as archive:
            for name, rows in (("en.jsonl.gz", records), ("en-forms.jsonl.gz", pages)):
                archive.writestr(name, gzip.compress("".join(json.dumps(x) + "\n" for x in rows).encode()))
        (folder / "old.xml").write_text(OLD, encoding="utf-8")
        self.stats = L.build(folder / "in.zip", folder / "old.xml", load("la"), folder / "out.sqlite")
        self.pack = Pack(folder / "out.sqlite")
        self.addCleanup(self.pack.db.close)

    def records(self, word):
        return {x["edition"]: x["record"] for x in self.pack.lookup(word)}

    def test_the_old_dictionary_goes_under_the_title_of_wiktionary(self):
        self.assertEqual({"en", "la"}, set(self.records("Iuno")))
        self.assertIn("goddess", json.dumps(self.records("Iuno")["la"]["text"]))

    def test_a_word_of_one_work_is_kept(self):
        self.assertEqual("xȳzo", self.records("xyzo")["la"]["head"])
        self.assertEqual("to test", self.records("xyzo")["la"]["senses"][0]["definition"])

    def test_contracted_forms_are_marked(self):
        forms = {x["form"]: x["tags"] for x in self.records("amo")["en"]["forms"]}
        self.assertIn("contracted", forms["amāsset"])

    def test_quotation_marks_around_an_example_are_removed(self):
        self.assertEqual(["a b", "a", '"a" b', ""], [L.unquoted(x) for x in ('"a b"', "“a", '"a" b', "")])

    def article(self, **more):
        article = L.Wiktionary({"word": "tenacia", "pos": "noun", "senses": [{"glosses": ["x"]}], "forms": [
            {"form": "tenācia", "tags": ["canonical"]}, {"form": "tenāciōrum", "source": "declension", "tags": ["genitive", "plural"]}]})
        article.rest |= {"principal": "tenācia, tenāciae", "features": ["feminine"]} | more
        return article

    def fix(self, what, old, new, principal=""):
        return {"what": what, "old": old, "new": new, "principal": principal}

    def test_the_last_line_of_a_quotation_is_kept(self):
        self.assertEqual(L.quotation("Bene facis,", "meritō tē amō.", "I'm obliged to you.", True), ("Bene facis, meritō tē amō.", "I'm obliged to you."))
        self.assertEqual(L.quotation("Vergilius, Aeneis, Book V", "Superanda omnis fortuna ferendo est.", "Bear it.", False)[0], "Superanda omnis fortuna ferendo est.")
        self.assertEqual(L.quotation("oppida Carmaniae Zetis", "the towns of Carmania and the rest", "", True)[1], "the towns of Carmania and the rest")
        self.assertEqual(L.quotation("Quid agis?", "trochaic septenarius", "What?", True)[0], "Quid agis?")

    def test_a_table_is_built_again(self):
        article = self.article()
        self.assertTrue(L.correct(article, self.fix("table", "1", "tenāci")))
        self.assertIn({"form": "tenāciārum", "tags": ["genitive", "plural"]}, article.forms)
        self.assertFalse(L.correct(article, self.fix("table", "1", "tenāci")))

    def test_a_fix_is_only_for_its_word(self):
        self.assertFalse(L.correct(self.article(), self.fix("gender", "", "masculine", "tenācia, tenāciōrum")))
        article = self.article()
        self.assertTrue(L.correct(article, self.fix("gender", "", "masculine")))
        self.assertEqual(["masculine"], article.rest["features"])

    def test_long_vowels_change_every_form(self):
        article = self.article(pronunciations=[["/x/", []]])
        L.correct(article, self.fix("vowels", "tenāci", "tenaci"))
        self.assertEqual(("tenacia", "tenacia, tenaciae", "tenaciōrum"), (article.head, article.rest["principal"], article.forms[0]["form"]))
        self.assertNotIn("pronunciations", article.rest)

    def test_forms_lead_to_their_word_without_long_vowels(self):
        found = {row[0] for row in self.pack.db.execute("SELECT form FROM surface")}
        self.assertLessEqual({"amaui", "amasset"}, found)


if __name__ == "__main__":
    unittest.main()
