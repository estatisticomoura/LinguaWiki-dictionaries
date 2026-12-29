#!/usr/bin/env python3
"""Preflight, recover and reprepare the English source from local original XML.

Uses the exact prepared dump and manifest. Never invalidates existing shards;
the dependency-augmented source is a separate generation. No network.
"""
import argparse
import json
from pathlib import Path
import tempfile

from audit_direct_transclusions import preflight
from polish_direct_sample import digest
from recover_direct_dependencies import augment
from recover_polish_transclusion_parts import recover_parts
from run_direct_extraction import prepare


def repair(prepared,xml,manifest,original_parts,work,interwiki=None):
    prep=json.loads((prepared/"prepare.json").read_text())
    if prep["edition"]!="en" or prep["sample_only"] or prep["manifest_sha256"]!=digest(manifest) or prep["sample_sha256"]!=digest(xml):
        raise ValueError("Require the exact full prepared English source and manifest")
    work.mkdir(parents=True,exist_ok=True)
    identity={"prepare_sha256":digest(prepared/"prepare.json"),
              "manifest_sha256":digest(manifest),"xml_sha256":digest(xml),
              "interwiki_sha256":digest(interwiki) if interwiki else None,
              "preflight_implementation_sha256":digest(Path(__file__).with_name("audit_direct_transclusions.py"))}
    marker=work/"identity.json"
    if marker.exists():
        from polish_progress_compat import previous
        key="preflight_implementation_sha256"
        old={**identity,key:previous({"audit_direct_transclusions.py":identity[key]})["audit_direct_transclusions.py"]}
        if json.loads(marker.read_text()) not in (identity,old):raise ValueError("Repair inputs changed; choose new work directory")
    else:marker.write_text(json.dumps(identity)+"\n")
    pf=work/"preflight"
    if not pf.exists():
        with tempfile.TemporaryDirectory(prefix=".preflight-",dir=work) as tmp:
            d=Path(tmp)
            preflight(prepared,d/"evidence.jsonl",d/"report.json",d/"targets.json")
            d.rename(pf)
    proof=json.loads((pf/"report.json").read_text())
    if (proof["prepare_sha256"]!=identity["prepare_sha256"] or proof["targets_sha256"]!=digest(pf/"targets.json") or
        proof["evidence_sha256"]!=digest(pf/"evidence.jsonl")):raise ValueError("Preflight integrity failure")
    recovery=recover_parts(manifest,pf/"targets.json",original_parts,work/"recovery")
    if recovery["original_parts_unavailable"] and recovery["missing"]:
        return {"state":"waiting_for_original_parts","recovery":recovery}
    if not recovery["recovered"]:
        return {"state":"no_recovered_dependencies","recovery":recovery}
    final=work/"augmented"
    if not final.exists():
        with tempfile.TemporaryDirectory(prefix=".augmented-",dir=work) as tmp:
            d=Path(tmp)
            fragments=[(Path(f),Path(m)) for f,m in recovery["fragments"]]
            augment(xml,manifest,fragments,d/"source.xml.bz2",d/"manifest.json")
            # prepare requires a fresh directory and verifies source hash.
            prepare(d/"source.xml.bz2",d/"manifest.json",d/"prepared","en",interwiki)
            d.rename(final)
    newprep=json.loads((final/"prepared"/"prepare.json").read_text())
    if (newprep["candidate_count"]!=prep["candidate_count"] or newprep["manifest_sha256"]!=digest(final/"manifest.json") or
        digest(final/"source.xml.bz2")!=newprep["sample_sha256"] or digest(final/"prepared"/"wtp.sqlite")!=newprep["db_sha256"]):
        raise ValueError("Augmented prepare integrity failure")
    return {"state":"prepared_experimental","release_ready":False,"prepared":str(final/"prepared"),
            "recovery":recovery,"candidate_count":newprep["candidate_count"],
            "unresolved_original_targets":recovery["missing"]}


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("prepared","xml","manifest","original_parts","work"):p.add_argument(name,type=Path)
    p.add_argument("--interwiki",type=Path)
    a=p.parse_args()
    result=repair(a.prepared,a.xml,a.manifest,a.original_parts,a.work,a.interwiki)
    # A blocked state is machine-readable and nonzero for automation.
    print(json.dumps(result,ensure_ascii=False,indent=2))
    if result["state"]=="waiting_for_original_parts":raise SystemExit(2)
