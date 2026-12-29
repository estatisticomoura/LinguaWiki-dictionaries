import gzip
import json
from pathlib import Path
import sys
import tempfile
import unittest
TOOLS=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(TOOLS))
from polish_stage5 import nominal_analyses,finite_analyses,refine_participle,refine_finite,reflexive_gender,pronoun_rows,run
from build_dictionary_pack import file_checksum
from test_polish_morphology import lemma,write

class Stage5Test(unittest.TestCase):
    def test_positional_tags_and_syncretism(self):
        a=nominal_analyses("pact:sg:nom.voc:m1.m2.m3:imperf:aff")
        self.assertEqual([{"participle","active","singular","nominative","vocative","masculine","animate","inanimate"}],a)
        a=nominal_analyses("pact:pl:gen.loc:m1.m2.m3.f.n:imperf:aff")
        self.assertEqual({"virile","nonvirile"},{next(iter(x&{"virile","nonvirile"})) for x in a})
        self.assertEqual([],nominal_analyses("adj:sg:unknown:f:pos"))
        self.assertEqual([],nominal_analyses("adj:sg:nom:f:com"))
    def test_preserve_correlations(self):
        a=nominal_analyses("pact:sg:nom.voc:m1.m2.m3:imperf:aff")+nominal_analyses("pact:pl:nom.voc:m1:imperf:aff")
        r=refine_participle(["participle","active","singular","plural"],a)
        self.assertEqual(2,len(r))
        self.assertTrue(any({"singular","masculine"}<=x and "plural" not in x for x in r))
        self.assertTrue(any({"plural","virile"}<=x and "singular" not in x for x in r))
        self.assertEqual([],refine_participle(["participle","passive"],a))
    def test_finite_and_medial_reflexive(self):
        self.assertEqual({"past","singular","first-person","feminine"},refine_finite(["past","singular","first-person"],finite_analyses("praet:sg:f:pri:imperf")))
        self.assertIsNone(refine_finite(["past","singular","first-person","masculine"],finite_analyses("praet:sg:f:pri:imperf")))
        self.assertEqual("feminine",reflexive_gender("byłabym się uczyła",{"conditional","singular","first-person"}))
        self.assertIsNone(reflexive_gender("byłabym się uczył",{"conditional","singular","first-person"}))
    def test_pronoun_cross_source(self):
        sg=[("ten","adj:sg:nom.voc:m1.m2.m3:pos",""),("ta","adj:sg:nom.voc:f:pos",""),("to","adj:sg:nom.voc:n:pos",""),("tę","adj:sg:acc:f:pos",""),("tymi","adj:pl:inst:m1.m2.m3.f.n:pos","")]
        en=[{"form":"ten","tags":["singular","masculine","nominative","vocative"]},{"form":"ta","tags":["singular","feminine","nominative","vocative"]},{"form":"to","tags":["singular","neuter","nominative","vocative"]}]
        out,count=pronoun_rows("ten",sg,en)
        self.assertEqual(6,count)
        self.assertEqual({"ten","ta","to"},{x["form"] for x in out})
        self.assertEqual([],pronoun_rows("ten",sg,en[:2])[0])
    def test_verified_pipeline(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);base,prev,sg,en,out,audit,report=[p/x for x in ["base","prev","sg.gz","en.gz","out.gz","audit.gz","report"]]
            write(base,[lemma("czytać",[("czytająca","participle active singular feminine"),("byłbym się czytał","conditional singular first-person")])])
            write(en,[])
            Path(str(en)+".json").write_text(json.dumps({"source_sha256":"raw","cache_sha256":file_checksum(en)}))
            prev.write_text(json.dumps({"prototype":3,"release_ready":False,"output_sha256":file_checksum(base),"primary":{"edition":"plwiktionary","sha256":"pl"},"secondary":{"edition":"enwiktionary","sha256":"raw"}}))
            with gzip.open(sg,"wt") as f:f.write("#!DICT-ID pl.sgjp.test\n#<COPYRIGHT>\nTest notice\n#</COPYRIGHT>\nczytająca\tczytać\tpact:sg:nom.voc:f:imperf:aff\t\t\n")
            result=run(base,prev,sg,en,out,audit,report)
            self.assertEqual(1,result["counts"]["participle_input_rows_case_resolved"])
            self.assertEqual(1,result["counts"]["medial_conditional_rows"])
            self.assertEqual("Test notice",result["sgjp"]["copyright_notice"])
            self.assertFalse(result["release_ready"])

if __name__=="__main__":unittest.main()
