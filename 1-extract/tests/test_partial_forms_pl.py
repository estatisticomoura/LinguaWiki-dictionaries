import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import unittest
from headword_forms_pl import parse_template,recover_record
from compare_forms_pl import matches


def tpl(kind,lemma,expansion):
    return {"name":"pl-head","args":{"1":kind,"2":lemma},"expansion":expansion}


class PartialEvidenceTests(unittest.TestCase):
    def test_adjective_partial_and_explicit_independent_clauses(self):
        t=tpl("adjective form","Abrahamowy","Abrahamowych\n# inflection of Abrahamowy:\n## genitive/locative plural\n## virile accusative plural")
        with self.assertRaises(ValueError):parse_template("Abrahamowych","adj",t)
        got=parse_template("Abrahamowych","adj",t,evidence_mode=True)
        self.assertEqual(len(got),3)
        self.assertEqual([x["source_classification"] for x in got],["partial","partial","explicit"])
        self.assertEqual(got[0]["missing_dimensions"],["gender"])
        self.assertEqual(set(got[0]["tags"]),{"genitive","plural"})
        r=matches(got[0],[("Abrahamowy","adj:pl:gen.loc:m1.m2.m3.f.n:pos","")])
        self.assertEqual(r["status"],"constraint_candidates_corroborated")
        self.assertEqual({tuple(c["candidate_tags"]) for c in r["reference_candidates"]},
                         {("genitive","plural","virile"),("genitive","nonvirile","plural")})
        self.assertNotIn("virile",got[0]["tags"])

    def test_multi_axis_kept_as_one_constraint(self):
        a=parse_template("Anatolów","name",tpl("proper noun form","Anatol","Anatolów\n# genitive/accusative singular/plural of Anatol"),evidence_mode=True)
        self.assertEqual(len(a),1)
        self.assertEqual(a[0]["alternative_dimensions"],{"case":["accusative","genitive"],"number":["plural","singular"]})
        r=matches(a[0],[("Anatol","subst:pl:gen.acc:m1","")])
        self.assertEqual(r["status"],"constraint_candidates_partial")
        self.assertEqual(r["uncovered_alternatives"],{"number":["singular"]})
        self.assertEqual(len(r["reference_candidates"]),2)

    def test_impersonal_not_missing_agreement(self):
        a=parse_template("robiono","verb",tpl("verb form","robić","robiono\n# impersonal past of robić"),evidence_mode=True)[0]
        self.assertEqual(set(a["tags"]),{"impersonal","past"})
        self.assertEqual(a["not_applicable_dimensions"],["person","number","gender"])
        self.assertEqual(a["missing_dimensions"],[])
        self.assertEqual(matches(a,[("robić","imps:imperf","")])["status"],"explicit_dimensions_corroborated")
        with self.assertRaises(ValueError):parse_template("robiono","verb",tpl("verb form","robić","robiono\n# impersonal first-person past of robić"),evidence_mode=True)

    def test_mixed_flat_nested_and_no_suffix_promoted(self):
        a=parse_template("-y","suffix",tpl("noun form","-a","-y\n# inflection of -a:\n## nominative/accusative/vocative plural\n## genitive singular\n# (deprecative) nominative plural of -a"),evidence_mode=True)
        self.assertEqual(len(a),5)
        self.assertEqual(a[-1]["tags"],["deprecative","nominative","plural"])
        self.assertEqual(matches(a[-1],[])["status"],"bound_form_out_of_scope")
        with self.assertRaises(ValueError):parse_template("-y","suffix",tpl("noun form","-a","-y\n# inflection of -a:\n# nominative plural of -a"),evidence_mode=True)

    def test_ambiguous_reference_kept(self):
        a=parse_template("nowych","adj",tpl("adjective form","nowy","nowych\n# genitive plural of nowy"),evidence_mode=True)[0]
        r=matches(a,[("nowy:1","adj:pl:gen:m1:pos",""),("nowy:2","adj:pl:gen:m2:pos","")])
        self.assertEqual(r["status"],"constraint_reference_ambiguous")
        self.assertEqual(r["reference_ids"],["nowy:1","nowy:2"])
