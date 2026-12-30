import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gzip
import json
from pathlib import Path
import tempfile
import unittest
from contextlib import closing

from sgjp_index_pl import (build_reference, Reference, cells, decode_tag,
                                          table_rows, display_tables, candidates, sha)
from recheck_forms_pl import Reaudit, audit


class ReferenceTests(unittest.TestCase):
    def test_tag_ordering_and_no_invented_person(self):
        self.assertEqual(decode_tag("praet:sg:m1.m2.m3:perf")["table"],"past-stem")
        self.assertNotIn("person",cells("praet:sg:m1.m2.m3:perf")[0])
        self.assertEqual(decode_tag("fin:sg:pri:imperf.perf")["table"],"nonpast")
        self.assertEqual(cells("fin:sg:pri:imperf.perf")[0]["aspect"],"biaspectual")
        self.assertEqual(set(cells("imps:perf")[0]),{"aspect"})
        self.assertEqual(decode_tag("bogus:sg")["classification"],"unmodeled")
        forms=[["byli","praet:pl:m1:ter:imperf",[]],
               ["byłam","praet:sg:f:pri:imperf",[]],
               ["byłem","praet:sg:m1.m2.m3:pri:imperf",[]],
               ["byłeś","praet:sg:m1.m2.m3:sec:imperf",[]],
               ["były","praet:pl:m2.m3.f.n:ter:imperf",[]]]
        sorted_rows=table_rows(forms)
        self.assertEqual([f["form"] for f in sorted_rows],["byłem","byłam","byłeś","byli","były"])
        adj=display_tables(table_rows([["dobre","adj:pl:nom:m2.m3.f.n:pos",[]]]))
        self.assertEqual(len(adj[0]["cells"]),1)
        self.assertEqual(adj[0]["cells"][0]["slot"]["gender"],"nonvirile")

    def test_index_alias_and_competing_lexemes(self):
        with tempfile.TemporaryDirectory() as temp:
            d=Path(temp);p=d/"sgjp.gz";db=d/"reference.sqlite"
            rows=[
                "będący\tbyć\tpact:sg:nom.voc:m1.m2.m3:imperf:aff",
                "będącego\tbyć\tpact:sg:gen:m1.m2.m3.n:imperf:aff",
                "byłem\tbyć\tpraet:sg:m1.m2.m3:pri:imperf",
                "dobry\tdobry:A\tadj:sg:nom:m1.m2.m3:pos",
                "dobry\tdobry:Sm1\tsubst:sg:nom:m1",
                "bycie\tbyć\tger:sg:nom.acc:n:imperf:aff",
                "znany\tznać:Vi\tppas:sg:nom.voc:m1.m2.m3:imperf:aff",
                "znanego\tznać:Vi\tppas:sg:gen:m1.m2.m3.n:imperf:aff",
                "znany-wariant\tznać:Vi\tppas:sg:nom.voc:m1.m2.m3:imperf:aff",
                "tego\tten\tadj:sg:gen:m1.m2.m3.n:pos",
                "dwóch\tdwa\tnum:pl:gen:m1.m2.m3.f.n:congr:ncol",
            ]
            with gzip.open(p,"wt") as f:
                f.write("#!DICT-ID pl.sgjp.fixture\n#<COPYRIGHT>\nTest\n#</COPYRIGHT>\n"+"\n".join(rows)+"\n")
            report=build_reference(p,db)
            self.assertEqual(report["rows_roundtripped"],len(rows))
            self.assertEqual(report["unmodeled_tags"],{})
            with closing(Reference(db)) as ref:
                self.assertEqual(len(ref.rows("być")),4) # non-contiguous source segments
                self.assertEqual([c["identifier"] for c in candidates(ref,"dobry","adj")],["dobry:A"])
                self.assertEqual([c["identifier"] for c in candidates(ref,"dobry","noun")],["dobry:Sm1"])
                scanner=Reaudit(ref)
                base={"form_kind":"participle form","source_pos":"adj",
                      "target":"będący","surface":"będącego","tags":["participle","genitive","singular","masculine"]}
                result=scanner.outcome(base)
                self.assertEqual(result["status"],"dimensions_corroborated")
                self.assertEqual(result["evidence"][0]["reference_relation"],"derived-participle")
                self.assertEqual(scanner.outcome({**base,"target":"znany","surface":"znanego"})["status"],
                                 "multiple_reference_candidates")
                self.assertEqual(scanner.outcome({**base,"tags":["participle","nominative","singular","masculine"]})["status"],
                                 "no_compatible_dimensions")
                self.assertEqual(scanner.outcome({**base,"target":"będąca"})["status"],"no_reference_lemma_or_pos")
                a={"form_kind":"pronoun form","source_pos":"pron","target":"ten","surface":"tego",
                   "tags":["genitive","singular","neuter"]}
                self.assertEqual(scanner.outcome(a)["evidence"][0]["reference_relation"],"adjectival-pronoun-candidate")
                a={"form_kind":"numeral form","source_pos":"num","target":"dwa","surface":"dwóch",
                   "tags":["genitive","plural"]}
                self.assertEqual(scanner.outcome(a)["status"],"dimensions_corroborated")
                prior=d/"prior.jsonl";out=d/"out.gz"
                prior.write_text(json.dumps({"analysis":base,"status":"no_exact_lemma_surface","record_order":3})+"\n")
                ra=audit(ref,prior,out,sha(prior))
                self.assertEqual(ra["by_kind"]["participle form"]["dimensions_corroborated"],1)
                with gzip.open(out,"rt") as f:self.assertEqual(json.loads(f.readline())["analysis"],base)
                with self.assertRaisesRegex(ValueError,"hash mismatch"):
                    audit(ref,prior,d/"bad.gz","wrong")

    def test_local_stage14_restart(self):
        import sqlite3
        import zipfile
        import zlib
        from run_sgjp_index import run
        with tempfile.TemporaryDirectory() as temp:
            work=Path(temp);signature="a"*64
            gen=work/"processing/hybrid-generations"/signature
            gen.mkdir(parents=True)
            sg=work/"sgjp.gz"
            with gzip.open(sg,"wt") as f:
                f.write("#!DICT-ID pl.sgjp.fixture\n#<COPYRIGHT>\nTest\n#</COPYRIGHT>\n"
                        "będący\tbyć\tpact:sg:nom:m1.m2.m3:imperf:aff\n"
                        "będącego\tbyć\tpact:sg:gen:m1.m2.m3.n:imperf:aff\n"
                        "byłem\tbyć\tpraet:sg:m1.m2.m3:pri:imperf\n")
            (work/"source-files.json").write_text(json.dumps({"sgjp":{"path":sg.name,"sha256":sha(sg)}}))
            a={"form_kind":"participle form","source_pos":"adj","target":"będący",
               "surface":"będącego","tags":["participle","genitive","singular","masculine"]}
            (gen/"reference.jsonl").write_text(json.dumps({"analysis":a,"status":"no_exact_lemma_surface","record_order":1})+"\n")
            (gen/"reference.json").write_text(json.dumps({"sgjp_sha256":sha(sg),"analyses":1}))
            with closing(sqlite3.connect(gen/"hybrid.sqlite")) as db:
                db.executescript("""
                    CREATE TABLE meta(key,value);
                    CREATE TABLE title(id,exact_key);
                    CREATE TABLE record(id,title_id,edition,ordinal,pos,payload,lexical_senses);
                    CREATE TABLE form_evidence(record_id,ordinal,payload);
                    CREATE TABLE reference_evidence(record_id,ordinal,payload);
                    INSERT INTO meta VALUES ('schema','linguawiki.hybrid-staging.v1');
                    INSERT INTO title VALUES (1,'być');
                """)
                db.execute("INSERT INTO record VALUES (1,1,'en',0,'verb',?,1)",
                           (zlib.compress(json.dumps({"word":"być","pos":"verb","forms":[{"form":"byłem"}]}).encode()),))
                db.commit()
            outputs={n:sha(gen/n) for n in ("reference.json","reference.jsonl","hybrid.sqlite")}
            (gen/"checkpoint.json").write_text(json.dumps({"schema":"linguawiki.hybrid-pipeline-checkpoint.v1",
                "signature":signature,"full_candidate_scope":True,"outputs":outputs}))
            final=run(work,work/"stage14")
            self.assertEqual(run(work,work/"stage14"),final)
            self.assertEqual(outputs,{n:sha(gen/n) for n in outputs})
            with zipfile.ZipFile(final/"LinguaWiki-morfologia-relatorio.zip") as z:
                self.assertIsNone(z.testzip())
                self.assertEqual(len(z.namelist()),3)
                report=json.loads(z.read("supplementary-audit.json"))
                self.assertEqual(report["by_kind"]["participle form"]["dimensions_corroborated"],1)
                self.assertTrue(json.loads(z.read("paradigm-samples.json"))["titles"]["być"])
            from sgjp_coverage_pl import export_coverage
            dst=work/"coverage.zip"
            stats=export_coverage(work,final,dst)
            self.assertEqual(stats["spellings"]["en_only"],1)
            self.assertEqual(export_coverage(work,final,dst),stats)
            with zipfile.ZipFile(dst) as z:
                self.assertEqual(len(z.namelist()),4)
                self.assertEqual(json.loads(z.read("sgjp-coverage.json")),stats)
            (final/"sgjp-paradigms.json").write_text("corrupt")
            with self.assertRaisesRegex(ValueError,"checkpoint mismatch"):
                run(work,work/"stage14")
