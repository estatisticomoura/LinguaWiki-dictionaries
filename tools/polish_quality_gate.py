"""Candidate regression gate; never authorizes production on its own."""
import argparse
import json
from pathlib import Path


def evaluate_gate(report, previous, before_refs, after_refs):
    stage5=report.get("prototype")==4
    q=report["quality_v4"] if stage5 else report["quality_v3"]
    if stage5:
        q={"before":q["verb_table_before"],"after":q["verb_table_after"],"nominal_coverage":{}}
    before={ (x["pos"],x["lemma"],x["surface"],tuple(x["required"])):x["pass"] for x in before_refs["results"]}
    after={ (x["pos"],x["lemma"],x["surface"],tuple(x["required"])):x["pass"] for x in after_refs["results"]}
    checks={
        "record_count_preserved":report["counts"]["records"]==previous["counts"].get("polish_records",previous["counts"].get("records")),
        "same_benchmark_keys":before.keys()==after.keys(),
        "reference_regression_free":all(after.get(k,False) for k,v in before.items() if v),
        "no_increase_in_missing_modeled_verb_rows":q["after"].get("rows_missing",0)<=q["before"].get("rows_missing",0),
        "no_increase_in_conflicting_verb_rows":q["after"].get("rows_conflicting",0)<=q["before"].get("rows_conflicting",0),
        "no_increase_in_missing_nominal_reference_cells":q["nominal_coverage"].get("missing_after",0)<=q["nominal_coverage"].get("missing_before",0),
    }
    if stage5:
        checks.pop("no_increase_in_missing_nominal_reference_cells")
        checks["no_loss_of_complete_finite_rows"]=q["after"].get("finite_complete",0)>=q["before"].get("finite_complete",0)
        checks["sgjp_source_notice_present"]=bool(report.get("sgjp",{}).get("copyright_notice"))
    return {"checks":checks,"regression_passed":all(checks.values()),
            "production_eligible":False,
            "production_blockers":["Independent linguistic accuracy benchmark not approved",
                                   "Complete nonfinite/nominal coverage not established",
                                   "Android and release verification pending"]}


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for k in ["report","previous","before-refs","after-refs"]:p.add_argument("--"+k,type=Path,required=True)
    a=p.parse_args()
    result=evaluate_gate(*(json.loads(x.read_text()) for x in [a.report,a.previous,a.before_refs,a.after_refs]))
    print(json.dumps(result,indent=2))
    raise SystemExit(0 if result["regression_passed"] else 1)
