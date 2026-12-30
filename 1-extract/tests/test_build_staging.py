import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gzip,json,sqlite3,tempfile,unittest
from pathlib import Path
from build_staging import build,decode,options,suggest
from sample_xml_pl import digest


class HybridStagingTests(unittest.TestCase):
    def test_lossless_records_exact_titles_source_variants_and_hash_gate(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);streams=[];original={}
            def entry(word,gloss=None,template=None):
                r={"word":word,"pos":"verb" if template else "noun","lang_code":"pl","senses":[{"glosses":[gloss]} if gloss else {"tags":["no-gloss"]}]}
                if template:r["head_templates"]=[template]
                return r
            original["pl"]=[entry("żar","ognisko"),entry("żar","drugi"),entry("Żar","nazwa"),entry("być","istnieć")]
            original["en"]=[entry("żar","heat"),entry("zar","different spelling"),entry("dom","house"),
                entry("robiono",template={"name":"pl-head","args":{"1":"verb form","2":"robić"},"expansion":"robiono\n# impersonal past of robić"})]
            for ed,data in original.items():
                src=p/(ed+".gz");src.write_bytes(gzip.compress("".join(json.dumps(r,ensure_ascii=False)+"\n" for r in data).encode()))
                meta=p/(ed+".json")
                meta.write_text(json.dumps({"schema":"linguawiki.direct-bounded-snapshot.v1","edition":ed,"output_sha256":digest(src),
                    "completed_indices":[0],"statuses":{"ok":4},"records":len(data)}))
                streams.append((ed,src,meta))
            out=p/"staging.sqlite"
            report=build(out,streams)
            self.assertEqual(report["integrity"],"ok")
            self.assertEqual(report["records"],8)
            self.assertFalse(report["release_ready"])
            with sqlite3.connect(out) as db:
                for ed,vals in original.items():
                    self.assertEqual([decode(r[0]) for r in db.execute("SELECT payload FROM record WHERE edition=? ORDER BY ordinal",(ed,))],vals)
                self.assertEqual(suggest(db,"Ż"),["Żar","żar"])
                self.assertEqual(suggest(db,"zar"),["zar"])
                self.assertEqual(options(db,"żar","en")["selected"],"en")
                self.assertEqual(options(db,"dom","pl")["selected"],"en")
                self.assertEqual(options(db,"robiono")["form_editions"],["en"])
                self.assertEqual(options(db,"robiono")["lexical_definition_editions"],[])
                self.assertEqual(decode(db.execute("SELECT payload FROM form_evidence").fetchone()[0])["not_applicable_dimensions"],["person","number","gender"])
            from headword_forms_pl import recover_record
            a=recover_record(original["en"][-1],evidence_mode=True)[1][0]
            ref=p/"ref.jsonl";ref.write_text(json.dumps({"record_order":3,"analysis":a,"status":"explicit_dimensions_corroborated"})+"\n")
            report_path=p/"ref.json"
            refmeta={"schema":"linguawiki.polish-form-reference-audit.v1","audit_sha256":digest(ref),
                     "lexical_source_sha256":digest(streams[1][1]),"analyses":1,"counts":{"explicit_dimensions_corroborated":1}}
            report_path.write_text(json.dumps(refmeta))
            qualified=p/"qualified.sqlite";r=build(qualified,streams,(ref,report_path))
            self.assertEqual(r["reference_statuses"],{"explicit_dimensions_corroborated":1})
            with sqlite3.connect(qualified) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM reference_evidence").fetchone()[0],1)
            ref.write_text(json.dumps({"record_order":3,"analysis":{**a,"target":"incorrect"},"status":"explicit_dimensions_corroborated"})+"\n")
            refmeta["audit_sha256"]=digest(ref);report_path.write_text(json.dumps(refmeta))
            with self.assertRaises(ValueError):build(p/"wrongref.sqlite",streams,(ref,report_path))
            self.assertFalse((p/"wrongref.sqlite").exists())
            streams[1][1].write_bytes(b"tampered")
            with self.assertRaises(ValueError):build(p/"rejected.sqlite",streams)
            self.assertFalse((p/"rejected.sqlite").exists())
