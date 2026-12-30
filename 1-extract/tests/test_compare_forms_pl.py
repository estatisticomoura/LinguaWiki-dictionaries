import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import unittest
from compare_forms_pl import matches, shapes


class ReferenceAuditTests(unittest.TestCase):
    def analysis(self, kind, surface, target, tags, pos):
        return {"form_kind":kind,"surface":surface,"target":target,"tags":tags,"source_pos":pos}

    def test_nominal_syncretism_and_conflict(self):
        a=self.analysis("noun form","domu","dom",["locative","singular"],"noun")
        result=matches(a,[("dom","subst:sg:gen.loc:m3","")])
        self.assertEqual(result["status"],"explicit_dimensions_corroborated")
        a["tags"]=["dative","singular"]
        self.assertEqual(matches(a,[("dom","subst:sg:gen.loc:m3","")])["status"],"no_compatible_modeled_analysis")

    def test_no_guess_and_bound_forms(self):
        a=self.analysis("verb form","-ł","-ć",["past","masculine","singular","third-person"],"suffix")
        self.assertEqual(matches(a,[])["status"],"bound_form_out_of_scope")
        a=self.analysis("verb form","robił","robić",["past","masculine","singular","third-person"],"verb")
        self.assertEqual(matches(a,[])["status"],"no_exact_lemma_surface")
        self.assertEqual(matches(a,[("robić","praet:sg:m1.m2.m3:imperf","")])["status"],"unmodeled_reference_tag")

    def test_homographic_ids_preserved_and_partial(self):
        a=self.analysis("adjective form","ładnym","ładny",["locative","singular","masculine","animate"],"adj")
        r=matches(a,[("ładny:1","adj:sg:loc:m1.m2.m3:pos",""),("ładny:2","adj:sg:loc:m1:pos","")])
        self.assertEqual(r["status"],"explicit_dimensions_corroborated")
        self.assertTrue(r["multiple_reference_ids"])
        a["tags"]=["locative","singular","masculine","personal"]
        self.assertEqual(matches(a,[("ładny","adj:sg:loc:m1:pos","")])["status"],"partial_reference_dimensions")

    def test_explicit_deprecative_nominal(self):
        a=self.analysis("proper noun form","Adaśki","Adaśko",["deprecative","nominative","plural"],"name")
        refs=[("Adaśko:Sm1","depr:pl:nom.acc.voc:m2",""),("Adaśko:Sm1","subst:sg:gen:m1","")]
        r=matches(a,refs)
        self.assertEqual(r["status"],"explicit_dimensions_corroborated")
        self.assertEqual(r["reference_evidence"][0]["tag"],"depr:pl:nom.acc.voc:m2")
        self.assertNotIn("explicit_dimensions_corroborated",matches(a,refs[1:])["status"])

    def test_explicit_verbal_noun_reference_is_separate(self):
        import tempfile,json
        from pathlib import Path
        from compare_forms_pl import verbal_noun_links
        a=self.analysis("noun form","znaniu","znanie",["locative","singular"],"noun")
        r=[("znać:Vi","ger:sg:dat.loc:n:imperf:aff","")]
        self.assertEqual(matches(a,r)["status"],"no_comparable_reference_pos")
        self.assertEqual(matches(a,r,derived_noun=True)["status"],"derived_noun_paradigm_corroborated")
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"source.jsonl"
            row={"lang_code":"pl","word":"znanie","pos":"noun","senses":[{"tags":["noun-from-verb"],"form_of":[{"word":"znać"}]}]}
            p.write_text(json.dumps(row)+"\n")
            self.assertEqual(verbal_noun_links(p,{"znanie"}),{"znanie":"znać"})
            p.write_text(json.dumps(row)+"\n"+json.dumps(row)+"\n")
            self.assertEqual(verbal_noun_links(p,{"znanie"}),{})

    def test_finite_and_adjective_degree(self):
        a=self.analysis("verb form","robię","robić",["present","first-person","singular"],"verb")
        self.assertEqual(matches(a,[("robić","fin:sg:pri:imperf","")])["status"],"explicit_dimensions_corroborated")
        self.assertIn({"singular","locative","masculine","animate","comparative"},shapes("adj:sg:loc:m1:com"))

class BoundedSnapshotTests(unittest.TestCase):
    def test_committed_shards_only_and_hash_rejection(self):
        import tempfile, json, gzip, hashlib
        from pathlib import Path
        from collect_shards import collect
        from extract_shards import canonical, shard_paths
        from sample_xml_pl import digest
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);(p/"shards").mkdir()
            titles=["a","b"];(p/"titles.json").write_text(json.dumps(titles))
            setup={"edition":"en","titles_sha256":digest(p/"titles.json")}
            (p/"prepare.json").write_text(json.dumps(setup))
            import collect_shards
            runner=Path(collect_shards.__file__).with_name("extract_shards.py")
            signature=hashlib.sha256(canonical({"prepare":setup,"shard_size":1,"runner":digest(runner),
                "adapter":digest(runner.with_name("demonstratives_pl.py")),
                "adapter_entry":digest(runner.with_name("run_wiktextract.py"))}).encode()).hexdigest()
            rows,logs,meta=shard_paths(p,0)
            rows.write_bytes(gzip.compress(b'{"word":"a"}\n'))
            logs.write_bytes(gzip.compress(b'{}\n'))
            meta.write_text(json.dumps({"signature":signature,"titles_sha256":hashlib.sha256(canonical(["a"]).encode()).hexdigest(),
                "rows_sha256":digest(rows),"diagnostics_sha256":digest(logs),"status":{"ok":1},"issues":{},"records":1}))
            # Worker has started second shard, but not committed metadata.
            r2,l2,m2=shard_paths(p,1);r2.write_bytes(gzip.compress(b'{"word":"b"}\n'))
            result=collect(p,1,p/"out.gz",p/"report.json")
            self.assertEqual(result["completed_indices"],[0])
            self.assertFalse(result["release_ready"])
            self.assertEqual(gzip.decompress((p/"out.gz").read_bytes()),b'{"word":"a"}\n')
            rows.write_bytes(b"corrupt")
            with self.assertRaises(ValueError):
                collect(p,1,p/"out2.gz",p/"report2.json")
