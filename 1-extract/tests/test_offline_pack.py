import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
import zipfile

from read_entry_pl import interpret
from query_samples import VERSION, restore
from offline_pack import candidates, create, read_entry
from run_offline_pack import access, stratified, write_report


def parse(word,pos,kind,target,lines):
    template = {"name":"pl-head","args":{"1":kind+" form","2":target},"expansion":word+"\n"+lines}
    return interpret({"word":word,"pos":pos,"head_templates":[template]},"en")


class PackTest(unittest.TestCase):
    def test_qualified_blocks_do_not_leak(self):
        data = parse("kobiety","noun","noun","kobieta",
                     "# inflection of kobieta:\n## genitive singular\n# (Middle Polish) inflection of kobieta:\n## accusative plural")
        self.assertEqual([r["tags"] for r in data["analyses"]],[["genitive","singular"]])
        verb = parse("chodzi","verb","verb","chodzić",
                     "# third-person singular present of chodzić\n# (Masovian Borderland) second-person singular imperative of chodzić")
        self.assertEqual(verb["targets"],["chodzić"])
        self.assertEqual(verb["analyses"][0]["tags"],["present","singular","third-person"])
        self.assertEqual(len(verb["analyses"]),1)
        self.assertFalse(parse("chodzi","verb","verb","iść","# third-person singular present of chodzić")["targets"])

    def test_explicit_numeral_and_pronoun(self):
        two = parse("dwie","num","numeral","dwa","# nominative/accusative/vocative feminine plural of dwa")
        self.assertEqual(len(two["analyses"]),3)
        self.assertTrue(all({"plural","feminine"} <= set(a["tags"]) for a in two["analyses"]))
        pron = parse("niego","pron","pronoun","on,ono",
                     "# (after a preposition) genitive/accusative singular of on\n# (after a preposition) genitive singular of ono")
        self.assertEqual(pron["targets"],["on","ono"])
        self.assertEqual([a["target"] for a in pron["analyses"] if "accusative" in a["tags"]],["on"])
        self.assertTrue(all(a["usage"]=="after a preposition" for a in pron["analyses"]))

    def test_comparative(self):
        def targets(ed,gloss,bad):
            return interpret({"senses":[{"glosses":[gloss],"form_of":[{"word":bad}]}]},ed)["targets"]
        self.assertEqual(targets("en","comparative degree of dużo or wiele","dużo or wiele"),["dużo","wiele"])
        self.assertEqual(targets("pl","stopień wyższy od mało; w mniejszym stopniu","stopniu"),["mało"])
        self.assertEqual(targets("en","a multiword target","one or two"),["one or two"])

    def test_offline_read_and_report(self):
        titles = ["I","i","np.","dwie","dwa","się"]
        snapshot = dict(schema=VERSION,titles=titles,evidence=[],links=[],paradigms=[],records=[])
        for i,(w,language) in enumerate([("dwa","pl"),("dwa","en"),("dwie","en"),("np.","pl")]):
            raw = dict(word=w,pos="num",lang_code="pl",senses=[{"glosses":["two"],"examples":[{"text":"dwa psy"}]}])
            if w=="dwie":
                raw["senses"] = [{"form_of":[{"word":"dwa"}]}]
            snapshot["records"].append([i,w,language,i,1,1,0,raw])
        with tempfile.TemporaryDirectory() as folder, restore(snapshot) as (source,grammar):
            path = Path(folder)/"mini.sqlite"
            counts = create(source,grammar,path,{})
            self.assertEqual(counts["defined_titles"],2)
            with self.assertRaises(FileExistsError):
                create(source,grammar,path,{})
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(candidates(db,"i",1),["i"])
                self.assertEqual(candidates(db,"i"),["i","I"])
                self.assertEqual(candidates(db,"np"),["np."])
                self.assertEqual(candidates(db,"sie"),[])
                self.assertEqual(access(db,"dwie")["targets"],{"dwa":["en","pl"]})
                self.assertEqual([x["edition"] for x in read_entry(db,"dwa","en")],["en","pl"])
                self.assertEqual(read_entry(db,"dwa")[0]["senses"][0]["examples"][0]["text"],"dwa psy")
                self.assertFalse(stratified(source,grammar,db)["mismatches"])
                db.execute("UPDATE entry SET payload=(SELECT payload FROM entry WHERE id=2) WHERE id=0")
                self.assertEqual(stratified(source,grammar,db)["mismatches"],[0])
            report = write_report(counts,Path(folder)/"small.zip")
            self.assertNotEqual(report,write_report(counts,report))
            with zipfile.ZipFile(report) as z:
                self.assertEqual(z.namelist(),["offline-pack.json"])
                self.assertEqual(json.loads(z.read("offline-pack.json")),counts)
