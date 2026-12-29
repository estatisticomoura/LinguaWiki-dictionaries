import gzip
import json
from pathlib import Path
import sys
import tempfile
import unittest

TOOLS=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(TOOLS))
from polish_stage4 import compound_gender, normalize_verb, assessment, degree_markers, cell_keys, restore_cells, restore_adjective_identity, run
from polish_morphology import run as stage3
from polish_quality_gate import evaluate_gate
from test_polish_morphology import lemma, write

def form(word,tags,sense="1.1"):
    return {"form":word,"tags":tags.split(),"sense_index":sense}


class Stage4Test(unittest.TestCase):
    def test_compound_agreement_requires_both_parts(self):
        for text,tags,g in [
            ("byłbym czytał","conditional first-person singular","masculine"),
            ("byłabym czytała","conditional first-person singular","feminine"),
            ("byłoby czytało","conditional third-person singular","neuter"),
            ("bylibyśmy czytali","conditional first-person plural","virile"),
            ("byłybyście czytały","conditional second-person plural","nonvirile"),
            ("byłbym czytała","conditional first-person singular",None),
            ("byłabyś czytała","conditional first-person singular",None),
            ("byłabym uczyła się","conditional first-person singular","feminine")]:
            self.assertEqual(g,compound_gender(text,set(tags.split())),text)
        original="conditional first-person singular masculine".split()
        self.assertEqual(original,normalize_verb("byłabym czytała",original,True)[0])

    def test_spanning_artifact_only_known_tables(self):
        original="past impersonal singular plural first-person second-person third-person".split()
        after,origin=normalize_verb("czytano",original,True)
        self.assertEqual({"past","impersonal"},set(after))
        self.assertFalse(assessment("czytano",after)["conflicts"])
        self.assertEqual(original,normalize_verb("czytano",original,False)[0])
        self.assertEqual(original,normalize_verb("niejasne",original,True)[0])

    def test_participles_and_verbal_nouns(self):
        shape="participle active singular first-person second-person third-person".split()
        x,_=normalize_verb("czytająca",shape,True)
        self.assertEqual({"participle","active","singular","feminine"},set(x))
        self.assertEqual(["case"],assessment("czytająca",x)["missing"])
        shape="participle adverbial contemporary singular plural first-person second-person third-person".split()
        x,_=normalize_verb("czytając",shape,True)
        self.assertEqual({"participle","adverbial","contemporary"},set(x))
        self.assertFalse(assessment("czytając",x)["missing"])
        shape="participle past singular first-person second-person third-person".split()
        x,_=normalize_verb("zrobiony",shape,True)
        self.assertIn("passive",x)
        self.assertIn("masculine",x)

    def test_degree_marker_requires_valid_sense_and_anchor(self):
        f=[form("dobra","nominative singular feminine"),
           form("lepszy","comparative"),
           form("lepszy","nominative singular masculine"),
           form("lepsza","nominative singular feminine"),
           form("najlepszy","superlative"),
           form("najlepszy","nominative singular masculine"),
           form("dobry","nominative singular masculine","")]
        out,changed=degree_markers(f)
        self.assertEqual([2,3,5],changed)
        self.assertIn("comparative",out[3]["tags"])
        self.assertNotIn("superlative",out[6]["tags"])
        self.assertEqual([],degree_markers([f[1],f[0]])[1])

    def test_syncretic_cell_and_guard(self):
        shared=form("dobrych","genitive plural masculine nonvirile")
        self.assertEqual({("genitive","plural","virile"),("genitive","plural","nonvirile")},cell_keys("adj",shared))
        a=[form("domu","genitive singular"),form("domowi","dative singular"),form("domem","instrumental singular")]
        b=a+[form("dom","nominative singular")]
        self.assertEqual("dom",restore_cells("noun",a,b)[0][0]["form"])
        bad=[form("domie","genitive singular"),*b[1:]]
        self.assertEqual([],restore_cells("noun",a,bad)[0])
        self.assertEqual([],restore_cells("noun",a[:1],b)[0])

    def test_adjective_identity_and_invalid_reference(self):
        p=[form("dobra","nominative singular feminine"),form("dobra","vocative singular feminine"),
           form("dobre","nominative singular neuter"),form("dobre","vocative singular neuter"),
           form("dobrego","genitive singular masculine"),form("dobremu","dative singular masculine"),
           form("dobrego","accusative singular masculine animate")]
        en=p+[form("dobry","accusative singular masculine inanimate")]
        got=restore_adjective_identity("dobry",p,en)
        self.assertEqual(3,len(got))
        self.assertEqual([],restore_adjective_identity("dobry",p,en[:-1]))
        self.assertEqual(set(),cell_keys("adj",form("dobry","error-unrecognized-form nominative singular masculine")))
        self.assertEqual([],restore_adjective_identity("dobry",p,en[:-1]+[form("dobry","error-unrecognized-form accusative singular masculine inanimate")]))

    def test_gate_rejects_reference_regression(self):
        report={"counts":{"records":1},"quality_v3":{"before":{},"after":{},"nominal_coverage":{}}}
        previous={"counts":{"polish_records":1}}
        r={"pos":"verb","lemma":"być","surface":"jest","required":["present"],"pass":True}
        a={"results":[r]}; b={"results":[dict(r,**{"pass":False})]}
        gate=evaluate_gate(report,previous,a,b)
        self.assertFalse(gate["regression_passed"])
        self.assertFalse(gate["production_eligible"])

    def test_pipeline_and_verification(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d); pl,en,base,log,report,out,audit,meta=[p/x for x in ("pl","en","base","log","report","out.gz","audit.gz","meta")]
            write(pl,[lemma("czytać",[("byłbym czytał","conditional first-person singular")]),
                      lemma("dom",[("domu","genitive singular"),("domowi","dative singular"),("domem","instrumental singular")],pos="noun")])
            write(en,[lemma("dom",[("domu","genitive singular"),("domowi","dative singular"),("domem","instrumental singular"),("domach","locative plural")],pos="noun")])
            stage3(pl,en,base,log,report,stage3=True)
            result=run(base,report,en,out,audit,meta)
            self.assertEqual(3,result["prototype"])
            self.assertFalse(result["release_ready"])
            self.assertEqual(1,result["counts"]["rule:pl_compound_conditional_agreement_v1"])
            self.assertEqual(1,result["quality_v3"]["nominal_coverage"]["added_rows"])
            with gzip.open(out,"rt") as f:records=[json.loads(x) for x in f]
            self.assertIn("masculine",records[0]["forms"][0]["tags"])
            self.assertIn("domach",[f["form"] for f in records[1]["forms"]])
            with self.assertRaises(ValueError):run(pl,report,en,p/"bad",p/"badlog",p/"badmeta")

if __name__=="__main__": unittest.main()
