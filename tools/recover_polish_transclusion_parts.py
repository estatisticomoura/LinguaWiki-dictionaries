#!/usr/bin/env python3
"""Recover exact explicit dependency targets from original verified XML parts.

No network, guessing, or modification of the prepared extraction. Keep
per-part receipts for resumption; downstream augment/prepare can recover a
targeted set of affected Polish pages in a separate work directory.
"""
import argparse
import json
from pathlib import Path
import tempfile

from polish_direct_sample import digest
from recover_direct_dependencies import recover


def recover_parts(manifest,targets,source_dir,work):
    m=json.loads(manifest.read_text())
    if m.get("edition")!="en":raise ValueError("English source manifest required")
    mapping=json.loads(targets.read_text())
    if not isinstance(mapping,dict) or not all(isinstance(k,str) and isinstance(v,list) for k,v in mapping.items()):
        raise ValueError("Expected target-to-source-page dictionary")
    requested=set(mapping)
    # Run identity binds all receipts to exact target set and source manifest.
    identity={"manifest_sha256":digest(manifest),"targets_sha256":digest(targets)}
    work.mkdir(parents=True,exist_ok=True)
    marker=work/"identity.json"
    if marker.exists():
        if json.loads(marker.read_text())!=identity:raise ValueError("Recovery inputs changed; use fresh work")
    else:
        marker.write_text(json.dumps(identity)+"\n")
    found={};not_available=[];fragments=[]
    for part in m["source_parts"]:
        if not requested-found.keys():break
        name=part["source_file"]
        if Path(name).name!=name:raise ValueError("Invalid source file name")
        source=source_dir/name
        result_dir=work/name
        if result_dir.exists():
            receipt=json.loads((result_dir/"receipt.json").read_text())
            if (receipt["source_file"]!=name or receipt["source_sha256"]!=part["source_sha256"] or
                digest(result_dir/"fragment.bz2")!=receipt["fragment_sha256"]):
                raise ValueError("Recovery receipt integrity failed")
        elif not source.exists():
            not_available.append(name);continue
        else:
            with tempfile.TemporaryDirectory(prefix=".recovery-",dir=work) as tmp:
                d=Path(tmp)
                pending=d/"targets.json"
                pending.write_text(json.dumps(sorted(requested-found.keys()),ensure_ascii=False))
                receipt=recover(source,manifest,pending,d/"fragment.bz2")
                pending.unlink()
                (d/"receipt.json").write_text(json.dumps(receipt,ensure_ascii=False)+"\n")
                d.rename(result_dir)
        for title,info in receipt["found"].items():
            if title not in requested or title in found:raise ValueError("Unexpected or duplicate recovered title")
            found[title]=info
        if receipt["found"]:
            fragments.append([str(result_dir/"fragment.bz2"),str(result_dir/"receipt.json")])
    remaining=sorted(requested-found.keys())
    result={"schema":"linguawiki.polish-transclusion-recovery.v1",**identity,
            "release_ready":False,"requested":len(requested),"recovered":len(found),"missing":remaining,
            "original_parts_unavailable":not_available,"fragments":fragments,
            "affected_polish_pages":sorted({word for title in found for word in mapping[title]})}
    # This is a recovery plan, not a statement that definitions were resolved.
    tmp=work/"report.json.partial"
    tmp.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n")
    tmp.replace(work/"report.json")
    return result


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("manifest","targets","source_dir","work"):p.add_argument(name,type=Path)
    a=p.parse_args()
    print(json.dumps(recover_parts(a.manifest,a.targets,a.source_dir,a.work),ensure_ascii=False,indent=2))
