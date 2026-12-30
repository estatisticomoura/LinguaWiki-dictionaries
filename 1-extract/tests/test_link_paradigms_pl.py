import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from contextlib import closing
import gzip
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
import zipfile
import zlib

from link_paradigms_pl import match,tables_for
from sgjp_index_pl import Reference,build_reference,sha
from run_link_paradigms import run


def noun(title):
    return {"word":title,"pos":"noun","tags":["neuter"],"forms":[
        {"form":"znania","tags":["singular","genitive"]},
        {"form":"znaniu","tags":["singular","locative"]}]}


class EntryGrammar(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work=Path(tmp.name)
        self.sg=self.work/"sgjp.gz"
        self.rows=[
            "znanie\tznać:Vi\tger:sg:nom.acc:n:imperf:aff",
            "znania\tznać:Vi\tger:sg:gen:n:imperf:aff",
            "znaniu\tznać:Vi\tger:sg:dat.loc:n:imperf:aff",
            "znaniem\tznać:Vi\tger:sg:inst:n:imperf:aff",
            "znania\tznać:Vi\tger:pl:nom.acc:n:imperf:aff",
            "nieznanie\tznać:Vi\tger:sg:nom.acc:n:imperf:neg",
            "other\tother\tsubst:sg:nom:m3",
            "znania\tsample:1\tsubst:sg:gen:n",
            "znaniu\tsample:1\tsubst:sg:loc:n",
            "znania\tsample:2\tsubst:sg:gen:n",
            "znaniu\tsample:2\tsubst:sg:loc:n",
        ]
        with gzip.open(self.sg,"wt") as f:
            f.write("#!DICT-ID pl.sgjp.fixture\n#<COPYRIGHT>\nTest\n#</COPYRIGHT>\n"+"\n".join(self.rows)+"\n")

    def test_conservative_matching(self):
        index=self.work/"index.sqlite"
        build_reference(self.sg,index)
        with closing(Reference(index)) as ref:
            self.assertEqual(match(ref,noun("sample"))[0],"ambiguous")
            self.assertEqual(match(ref,noun("znanie"))[0],"no_matching_class")
            self.assertEqual(match(ref,noun("znanie"),"znać")[0],"linked")
            self.assertEqual(match(ref,{**noun("znanie"),"tags":["masculine"]},"znać")[0],"insufficient_agreement")
            self.assertEqual(match(ref,{**noun("znanie"),"forms":noun("znanie")["forms"][:1]},"znać")[0],"insufficient_source_forms")
            self.assertEqual(match(ref,noun("Znanie"),"znać")[0],"no_matching_class")

    def test_only_existing_records_and_explicit_vocative(self):
        generation=self.work/"processing/hybrid-generations"/("a"*64)
        generation.mkdir(parents=True)
        db_path=generation/"hybrid.sqlite"
        with closing(sqlite3.connect(db_path)) as db:
            db.executescript("""
                CREATE TABLE meta(key,value);
                INSERT INTO meta VALUES('schema','linguawiki.hybrid-staging.v1');
                CREATE TABLE title(id INTEGER PRIMARY KEY,exact_key TEXT UNIQUE);
                CREATE TABLE record(id INTEGER PRIMARY KEY,title_id,edition,ordinal,pos,lexical_senses,form_senses,payload);
                CREATE TABLE form_evidence(record_id,ordinal,payload);
                CREATE TABLE reference_evidence(record_id,ordinal,payload);
                INSERT INTO title VALUES(1,'znanie');
            """)
            form={"word":"znanie","pos":"noun","senses":[{"tags":["noun-from-verb"],"form_of":[{"word":"znać"}]}],
                  "forms":[{"form":"znanie","tags":["singular","vocative"]}]}
            for idx,ed,lex,src in [(1,"pl",1,noun("znanie")),(2,"en",0,form),(3,"pl",1,noun("znanie"))]:
                db.execute("INSERT INTO record VALUES(?,1,?,?,'noun',?,?,?)",
                           (idx,ed,idx,lex,1-lex,zlib.compress(json.dumps(src).encode())))
            db.commit()
        (self.work/"source-files.json").write_text(json.dumps({"sgjp":{"sha256":sha(self.sg),"path":self.sg.name}}))
        (generation/"reference.jsonl").write_text("")
        (generation/"reference.json").write_text(json.dumps({"analyses":0,"sgjp_sha256":sha(self.sg),"sgjp_rows_scanned":len(self.rows)}))
        outputs={n:sha(generation/n) for n in ["hybrid.sqlite","reference.json","reference.jsonl"]}
        (generation/"checkpoint.json").write_text(json.dumps({"schema":"linguawiki.hybrid-pipeline-checkpoint.v1",
            "full_candidate_scope":True,"signature":generation.name,"outputs":outputs}))
        dst=self.work/"review.zip"
        result=run(self.work,dst)
        self.assertEqual(result,run(self.work,dst))
        self.assertEqual(sha(db_path),outputs["hybrid.sqlite"])
        self.assertEqual(result["records_examined"],2)
        self.assertEqual(result["linked_titles"],1)
        self.assertEqual(result["shared_paradigms_stored"],1)
        self.assertEqual(result["invalid_links"],0)
        with zipfile.ZipFile(dst) as z:
            self.assertEqual(z.namelist(),["entry-grammar.json"])
        with closing(sqlite3.connect(next(self.work.glob("entry-grammar/*/grammar.sqlite")))) as grammar:
            self.assertEqual(tables_for(grammar,2),[])
            cells=tables_for(grammar,1)[0]["cells"]
            self.assertEqual(len(cells),7)
            self.assertEqual(cells[-1]["slot"],{"number":"singular","case":"vocative"})
            self.assertEqual(cells[-1]["forms"][0]["evidence"],[{"wiktionary":"en","ordinal":2}])
            self.assertEqual(grammar.execute("SELECT value FROM meta WHERE key='license_notice'").fetchone()[0],"Test")
            self.assertEqual(grammar.execute("SELECT count(*) FROM paradigm WHERE identifier='other'").fetchone()[0],0)
        db_path.write_bytes(b"corrupt")
        with self.assertRaisesRegex(ValueError,"Hybrid identity mismatch"):
            run(self.work,dst)
