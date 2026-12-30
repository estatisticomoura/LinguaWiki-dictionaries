import bz2
import contextlib
import gzip
import json
from pathlib import Path
import sys
import tempfile
import unittest
from xml.sax.saxutils import escape

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import compare_editions as C  # noqa: E402
import extract_pair  # noqa: E402
import language  # noqa: E402
import tables_cs  # noqa: E402

ENDINGS = {"singular": ["a", "y", "ě", "u", "o", "ě", "ou"], "plural": ["y", "", "ám", "y", "y", "ách", "ami"]}


def noun(word, change=None, pos="noun", sex="feminine"):
    stem = word[:-1]
    forms = [{"form": (change or {}).get((number, case), stem + ending), "tags": [case, number]}
             for number, endings in ENDINGS.items() for case, ending in zip(C.CASES, endings)]
    return {"word": word, "pos": pos, "senses": [{"glosses": ["x"], "tags": [sex]}], "forms": forms}


class LanguageTest(unittest.TestCase):
    def test_section_of_each_edition(self):
        self.assertTrue(language.has_section("cs", "cs", "== [[čeština]] ==\r\n=== x ==="))
        self.assertTrue(language.has_section("cs", "en", "==Polish==\n\n==Czech==\n"))
        self.assertFalse(language.has_section("cs", "en", "===Czech===\n"))
        self.assertFalse(language.has_section("cs", "cs", "== slovenština ==\n"))
        with self.assertRaises(ValueError):
            language.load("xx")


LATIN = {
    "amabam": "==Latin==\n\n===Verb===\n{{head|la|verb form|head=amābam}}\n\n# {{inflection of|la|amō||1|s|impf|actv|indc}}",
    "amantis": "==Latin==\n===Pronunciation===\n* {{la-IPA|amantīs}}\n\n===Noun===\n{{head|la|noun form}}\n\n# {{infl of|la|amāns||gen|s}}\n#* A quotation\n\n==Spanish==\n# x",
    "amatus": "==Latin==\n\n===Participle===\n{{la-part|amātus}}\n\n# [[loved]]\n\n====Declension====\n{{la-adecl|amātus}}",
    "bona": "==English==\n# good\n\n==Latin==\n{{head|la|adjective form}}\n\n# {{inflection of|la|bonus||nom|f|s}}\n\n===Noun===\n{{la-noun|bona<1>}}\n\n# A good [[woman]].",
    "ad": "==Latin==\n===Preposition===\n{{head|la|preposition}}\n\n# [[toward]]",
    "casa": "==Spanish==\n# {{inflection of|la|x}}",
}


class LatinPagesTest(unittest.TestCase):
    def test_pages_of_forms_are_kept_as_text(self):
        pages = "".join(f"<page><title>{title}</title><ns>0</ns><revision><text>{escape(text)}</text></revision></page>" for title, text in LATIN.items())
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            dump = work / "dump.xml.bz2"
            dump.write_bytes(bz2.compress(f"<mediawiki>{pages}</mediawiki>".encode()))
            sha1 = extract_pair.base.digest(dump, "sha1")
            with open(work / "screen", "w") as screen:
                with contextlib.redirect_stdout(screen), contextlib.redirect_stderr(screen):
                    _, manifest = extract_pair.keep_language([(dump, sha1)], work, "en", "la", 1)
            manifest = json.loads(manifest.read_text())
            self.assertEqual(["ad", "amatus", "bona"], manifest["anchors"])
            self.assertEqual(2, manifest["counts"]["form pages"])
            with gzip.open(work / "en-forms.jsonl.gz", "rt", encoding="utf-8") as source:
                forms = dict(json.loads(line) for line in source)
            self.assertEqual({"amabam", "amantis"}, set(forms))
            self.assertNotIn("Spanish", forms["amantis"])


class CzechTablesTest(unittest.TestCase):
    def test_noun_keeps_forms_equal_to_the_title(self):
        found = tables_cs.forms("Substantivum (cs)", {"snom": "žena", "sgen": "ženy", "pgen": "—", "pins": "ženami / (ob.) ženama"}, "žena")
        self.assertEqual([("žena", ["nominative", "singular"], []), ("ženy", ["genitive", "singular"], []),
                          ("ženami", ["instrumental", "plural"], []), ("ženama", ["instrumental", "plural"], ["ob."])], found)

    def test_animate_column_follows_the_other_one(self):
        found = tables_cs.forms("Adjektivum (cs)", {"sgenm": "malého", "saccm": "malý", "saccma": "malého", "pnomm": "malé"}, "malý")
        tags = {(word, *tags) for word, tags, _ in found}
        self.assertIn(("malého", "genitive", "singular", "masculine", "animate"), tags)
        self.assertIn(("malého", "accusative", "singular", "masculine", "animate"), tags)
        self.assertNotIn(("malý", "accusative", "singular", "masculine", "animate"), tags)
        self.assertNotIn(("malé", "nominative", "plural", "masculine", "animate"), tags)

    def test_verb(self):
        found = dict((word, tags) for word, tags, _ in tables_cs.forms(
            "Sloveso (cs)", {"dok": "ano", "spre1": "udělám", "pimp1": "udělejme", "pactf": "udělaly", "ptra": "skrýt"}, "udělat"))
        self.assertEqual(["first-person", "singular", "indicative", "future"], found["udělám"])
        self.assertEqual(["first-person", "plural", "imperative"], found["udělejme"])
        self.assertEqual(3, len(found))

    def test_mistaken_parameter_is_reported(self):
        self.assertEqual(["sadtma"], tables_cs.unknown("Zájmeno adj (cs)", {"sadtma": "x", "sdatm": "y", 1: "z"}))
        self.assertEqual([], tables_cs.unknown("Sloveso (cs)", {"dok": "ano", "spre1": "x", "mtra": "skrýt"}))


class CompareTest(unittest.TestCase):
    def read(self, *records):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "x.gz"
            with gzip.open(path, "wt", encoding="utf-8") as target:
                target.writelines(json.dumps(x) + "\n" for x in records)
            return C.read(path)

    def test_analogy_says_which_edition_is_wrong(self):
        words = [x + "ina" for x in ("mal", "rod", "hod", "kraj", "nov", "skup", "dol", "bažan")]
        cell = ("singular", "dative")
        good = [noun(x) for x in words]
        own = self.read(*good, noun("rovina", {cell: "rovinu"}), noun("tkanina"), noun("plenina", {cell: "plenně"}))
        english = self.read(*good, noun("rovina"), noun("tkanina", {cell: "tkaninně"}), noun("vidina", {cell: "vidně"}),
                            noun("dedina", {(n, c): "z" for n in C.NUMBERS for c in C.CASES}))
        rows, counts = C.compare(own, english)
        self.assertEqual([["rovina", "noun", "feminine", "singular dative", "rovinu", "rovině"]], rows["one"])
        self.assertEqual([["tkanina", "noun", "feminine", "singular dative", "tkanině", "tkaninně"]], rows["two"])
        self.assertEqual([["plenina", "noun", "feminine", "singular dative", "plenně", "plenině"]], rows["one alone"])
        self.assertEqual("vidina", rows["two alone"][0][0])
        self.assertEqual(8, counts["noun: equal"])

    def test_two_endings_used_side_by_side_are_variants(self):
        cell = ("plural", "nominative")
        def person(word, *forms):
            record = noun(word + "a", pos="noun", sex="feminine")
            record["forms"] = [f for f in record["forms"] if tuple(f["tags"]) != cell[::-1]]
            return record | {"forms": record["forms"] + [{"form": word + x, "tags": list(cell)} for x in forms]}
        own = self.read(*(person(x, "ové", "i") for x in ("dar", "mar", "kar")), person("nov", "ové"), person("tar", "ové, tari*"))
        english = self.read(person("nov", "i"), person("tar", "i"))
        rows, counts = C.compare(own, english)
        self.assertEqual(["nova"], [row[0] for row in rows["variants"]])
        self.assertEqual(1, counts["noun: equal"])
        self.assertEqual([], rows["undecided"] + rows["one"] + rows["two"])

    def test_homographs_need_the_same_gender(self):
        x, y = ("feminine", {"a": {"1"}}), ("masculine animate", {"a": {"2"}})
        self.assertEqual(("feminine", {"a": {"1"}}, {"a": {"1"}}), C.pair([x, y], [x]))
        self.assertIsNone(C.pair([x], [y]))
        self.assertIsNone(C.pair([(None, {}), x], [(None, {})]))

    def test_adjective_and_verb_cells(self):
        self.assertEqual([("singular", "genitive", "animate"), ("singular", "genitive", "inanimate"), ("singular", "genitive", "neuter")],
                         C.slots("adjective", {"singular", "genitive", "masculine", "neuter"}))
        self.assertEqual([("plural", "first-person", "imperative")], C.slots("verb", {"plural", "first-person", "imperative"}))
        self.assertEqual([], C.slots("verb", {"plural", "first-person", "conditional"}))


if __name__ == "__main__":
    unittest.main()
