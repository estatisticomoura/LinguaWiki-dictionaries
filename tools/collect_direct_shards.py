#!/usr/bin/env python3
"""Snapshot already completed, provenance-verified direct extraction shards.

May be run during extraction. A bounded snapshot is not a finalized full
run, cannot be passed off as one, and includes only metadata committed
by the worker. This does not modify the prepared source or any shard.
"""
from polish_progress import track
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import shutil

from polish_direct_sample import digest
from run_direct_extraction import canonical, shard_paths, verify_shard


def collect(work, chunk_size, output, report):
    if chunk_size<1:raise ValueError("Positive chunk size required")
    if output.exists() or report.exists():raise FileExistsError("Use fresh output paths")
    setup=json.loads((work/"prepare.json").read_text())
    if digest(work/"titles.json")!=setup["titles_sha256"]:raise ValueError("Title index checksum mismatch")
    runner=Path(__file__).with_name("run_direct_extraction.py")
    signature=hashlib.sha256(canonical({"prepare":setup,"shard_size":chunk_size,
        "runner":digest(runner),"adapter":digest(runner.with_name("polish_direct_demonstrative.py")),
        "adapter_entry":digest(runner.with_name("run_polish_direct.py"))}).encode()).hexdigest()
    titles=json.loads((work/"titles.json").read_text())
    # Take immutable metadata names first, so new shards appearing during
    # verification cannot change the scope. Meta is written last.
    indices=sorted(int(p.stem) for p in (work/"shards").glob("*.json") if p.stem.isdigit())
    n=(len(titles)+chunk_size-1)//chunk_size
    counts,issues=Counter(),Counter();records=0
    if not indices:raise ValueError("No completed shards")
    tmp=output.with_name(output.name+".partial")
    with tmp.open("xb") as out:
        for i in track(indices,"Consolidação "+setup["edition"].upper(),len(indices),"lotes",1):
            if i>=n:raise ValueError("Unexpected shard index")
            m=verify_shard(work,i,titles[i*chunk_size:(i+1)*chunk_size],signature)
            if not m:raise ValueError("Committed metadata without completed shard")
            counts.update(m["status"]);issues.update(m["issues"]);records+=m["records"]
            with shard_paths(work,i)[0].open("rb") as f:shutil.copyfileobj(f,out)
    tmp.replace(output)
    result={"schema":"linguawiki.direct-bounded-snapshot.v1","release_ready":False,
            "edition":setup["edition"],"prepare_sha256":digest(work/"prepare.json"),
            "signature":signature,"chunk_size":chunk_size,"completed_indices":indices,
            "total_shards":n,"candidate_count":len(titles),"records":records,
            "statuses":dict(counts),"issues":dict(issues),"output_sha256":digest(output)}
    report.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n")
    return result


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("work",type=Path);p.add_argument("output",type=Path);p.add_argument("report",type=Path)
    p.add_argument("--chunk-size",required=True,type=int)
    args=p.parse_args()
    print(json.dumps(collect(args.work,args.chunk_size,args.output,args.report),indent=2))
