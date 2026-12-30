import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
import zipfile
import zlib
from contextlib import closing

import run_top500 as extended
from read_entry_pl import interpret
from run_top100 import probe, words, run, sha


class Top100Test(unittest.TestCase):
    def test_frequency_order(self):
        w=words()
        self.assertEqual(len(w),100)
        self.assertEqual(w[:5],["w","i","nie","na","się"])
        self.assertEqual(hashlib.sha256("\n".join(w).encode()).hexdigest(),
                         "726c49537afac4803f33b323fbb22cefdfcb07e43a2521afc874e31df03db382")

    def test_extended_panel_and_priority(self):
        sample=extended.words()
        self.assertEqual(len(sample),500)
        self.assertEqual(sample[:100],words())
        self.assertEqual(len(set(sample) & set(extended.EXPECTED)),96)
        self.assertEqual(extended.EXPECTED["dzieci"],["dziecko"])
        self.assertEqual(extended.EXPECTED["będziesz"],["być"])
        self.assertEqual(extended.exact_first("być",["BYĆ","Być","być","być może"]),
                         ["być","BYĆ","Być","być może"])
        self.assertEqual(extended.exact_first("sie",["się","siebie"]),["się","siebie"])

    def test_forms_and_homographs(self):
        verb={"word":"jestem","pos":"verb","lang_code":"pl",
              "head_templates":[{"name":"pl-head","args":{"1":"verb form","2":"być"},
                                 "expansion":"jestem\n# first-person singular present of być"}],
              "senses":[{"glosses":["Jestem głodny. ― I’m hungry."]}]}
        result=interpret(verb,"en")
        self.assertEqual(result["targets"],["być"])
        self.assertEqual(result["definitions"],[])
        self.assertEqual(result["examples"][0]["text"],"Jestem głodny.")
        self.assertIn("first-person",result["analyses"][0]["tags"])
        self.assertTrue(interpret({**verb,"pos":"intj","head_templates":[]},"en")["definitions"])
        self.assertTrue(interpret({**verb,"senses":[{"glosses":["an independent definition"]}]},"en")["definitions"])
        self.assertEqual(interpret({"pos":"pron","senses":[{"glosses":["od: ten (dla rzeczowników żywotnych)"]}]},"pl")["targets"],["ten"])

    def test_complete_readonly_report_and_missing_form(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            h=root/"processing/hybrid-generations"/("a"*64)/"hybrid.sqlite"
            g=root/"entry-grammar"/("b"*64)/"grammar.sqlite"
            for p in (h,g):p.parent.mkdir(parents=True)
            with closing(sqlite3.connect(h)) as db:
                db.executescript("""
                CREATE TABLE meta(key,value);
                INSERT INTO meta VALUES('schema','linguawiki.hybrid-staging.v1');
                CREATE TABLE title(id,exact_key,search_key);
                CREATE TABLE record(id,title_id,edition,ordinal,lexical_senses,glosses,form_senses,payload);
                CREATE TABLE form_evidence(record_id,target);
                """)
                for i,(word,ed,pos,gloss) in enumerate([("jest","pl","verb","3. lp czasownika być"),
                    ("być","pl","verb","istnieć"),("być","en","verb","to be"),("rok","pl","noun","rok kalendarzowy"),
                    ("i","pl","noun","litera")]):
                    if i!=2:db.execute("INSERT INTO title VALUES(?,?,?)",(i,word,word))
                    item={"word":word,"lang_code":"pl","pos":pos,"senses":[{"glosses":[gloss]}]}
                    if i==0:item["senses"][0]["form_of"]=[{"word":"być"}]
                    if word=="rok":item["forms"]=[{"form":"roku","tags":["singular","genitive"]}]
                    db.execute("INSERT INTO record VALUES(?,?,?,?,?,?,?,?)",
                               (i,1 if i==2 else i,ed,i,int(i!=0),1,int(i==0),zlib.compress(json.dumps(item).encode())))
                db.commit()
            with closing(sqlite3.connect(g)) as db:
                db.executescript("""
                CREATE TABLE meta(key,value);
                INSERT INTO meta VALUES('schema','linguawiki.entry-grammar.v1');
                CREATE TABLE link(record_id,paradigm,gaps);
                CREATE TABLE paradigm(id,payload);
                """)
                db.execute("INSERT INTO meta VALUES('hybrid_sha256',?)",(sha(h),))
                db.commit()
            identity=sha(h),sha(g)
            h.with_name("checkpoint.json").write_text(json.dumps({"full_candidate_scope":True,
                "signature":h.parent.name,"outputs":{"hybrid.sqlite":sha(h)}}))
            report=g.with_name("entry-grammar.json")
            report.write_text(json.dumps({"generation":h.parent.name,"hybrid_sha256":sha(h),"database_sha256":sha(g)}))
            g.with_name("checkpoint.json").write_text(json.dumps({"key":g.parent.name,"report_sha256":sha(report)}))
            dst=root/"top100.zip"
            r,p=run(root,dst)
            self.assertEqual(p,dst)
            with zipfile.ZipFile(p) as z:
                self.assertEqual(json.loads(z.read("top100.json")),r)
            data={row["word"]:row for row in r["cases"]}
            self.assertEqual(data["jest"]["resolved"],"via_lemma")
            self.assertEqual(data["być"]["direct"],["en","pl"])
            self.assertIn("expected_reading_missing",data["i"]["issues"])
            self.assertTrue(data["roku"]["alternate_expected_match"])
            self.assertIn("missing_exact_title",data["roku"]["issues"])
            dest=root/"top500.zip"
            full,path=extended.run(root,dest)
            self.assertEqual(full["panels"]["first100"]["size"],100)
            self.assertEqual(full["panels"]["next400"]["size"],400)
            self.assertEqual(full["panels"]["all"]["lemma_checked"],96)
            with zipfile.ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read("top500.json")),full)
                self.assertEqual(json.loads(archive.read("frequency-source.json"))["words"],extended.words())
            repeated=extended.replay(path)
            for name in ("panels","cases","extra_controls","grammar_controls"):
                self.assertEqual(full[name],repeated[name])
            self.assertEqual([case["resolved"] for case in full["cases"][:100]],
                             [case["resolved"] for case in r["cases"]])
            self.assertNotEqual(extended.run(root,dest)[1],dest)
            self.assertEqual((sha(h),sha(g)),identity)
            g.write_bytes(b"corrupt")
            with self.assertRaisesRegex(ValueError,"identity mismatch"):extended.run(root,dest)
            with self.assertRaisesRegex(ValueError,"identity mismatch"):run(root,dst)
