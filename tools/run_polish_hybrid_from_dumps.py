#!/usr/bin/env python3
"""One local command from verified original dumps to hybrid staging.

The input files are supplied by the operator (not fetched by this command).
Each preparation stage is checksum-verified and resumable. No Kaikki, no
external service call, no release upload. Use --prepare-only to validate sources and
recover explicit dependencies without spending hours extracting entries.
"""
import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import hashlib
import json
from pathlib import Path
import re
import tempfile

from assemble_direct_xml import assemble
from filter_direct_xml import filter_part
from polish_direct_sample import digest
from prepare_polish_transclusion_repair import repair
from run_direct_extraction import prepare
from run_polish_hybrid_pipeline import pipeline
from stage_direct_xml import stage


def read(path):
    return json.loads(path.read_text())


def write(path,value):
    tmp=path.with_name(path.name+".partial")
    tmp.write_text(json.dumps(value,ensure_ascii=False,indent=2)+"\n");tmp.replace(path)


def create_dir(target,fn):
    if target.exists():return
    with tempfile.TemporaryDirectory(prefix=".preparing-",dir=target.parent) as td:
        p=Path(td)/"generation"
        fn(p)
        p.rename(target)


def selected_parts(checksums):
    pattern=re.compile(r"^([0-9a-f]{40})\s+(enwiktionary-\d{8}-pages-articles-multistream\d+\.xml-p(\d+)p(\d+)\.bz2)$")
    parts=[]
    for line in checksums.read_text().splitlines():
        m=pattern.fullmatch(line.strip())
        if m:
            sha,name,first,last=m.groups();parts.append((int(first),int(last),sha,name))
    parts.sort()
    if not parts or parts[0][0]!=1 or any(x[0]>x[1] for x in parts) or any(y[0]!=x[1]+1 for x,y in zip(parts,parts[1:])):
        raise ValueError("Incomplete or non-contiguous English split checksum list")
    dates={p[3].split("-")[1] for p in parts}
    if len(dates)!=1:raise ValueError("Mixed English dump dates")
    return parts


def check_staged(xml,manifest,edition):
    m=read(manifest)
    if m["edition"]!=edition or m["sample_only"] or digest(xml)!=m["sample_sha256"]:
        raise ValueError("Staged XML manifest mismatch")
    return m


def check_prepared(work,xml,manifest,edition):
    p=read(work/"prepare.json")
    if (p["edition"]!=edition or p["sample_only"] or p["manifest_sha256"]!=digest(manifest)
        or p["sample_sha256"]!=digest(xml) or p["db_sha256"]!=digest(work/"wtp.sqlite")
        or p["titles_sha256"]!=digest(work/"titles.json")):
        raise ValueError("Prepared source integrity mismatch")
    return p


def command(pl_source,pl_sha1,en_source,en_checksums,sgjp,work,workers,chunk_size,prepare_only):
    if workers<1 or chunk_size<1:raise ValueError("Positive worker and chunk counts required")
    if len(pl_sha1)!=40 or any(c not in "0123456789abcdef" for c in pl_sha1):raise ValueError("Expected published PL SHA-1")
    parts=selected_parts(en_checksums)
    absent=[name for _,_,_,name in parts if not (en_source/name).is_file()]
    if absent:raise FileNotFoundError("Missing original English files: "+", ".join(absent))
    with pl_source.open("rb") as f:
        if hashlib.file_digest(f,"sha1").hexdigest()!=pl_sha1:raise ValueError("Published Polish SHA-1 mismatch")
    # Validate all original files up front. Their SHA-256 is also recorded
    # by filter_part for dependency recovery against the exact revision.
    for _,_,sha,name in parts:
        with (en_source/name).open("rb") as f:
            if hashlib.file_digest(f,"sha1").hexdigest()!=sha:raise ValueError("English SHA-1 mismatch: "+name)
    work.mkdir(parents=True,exist_ok=True)
    data=Path(__file__).parent/"data"/"interwiki"
    identity={"pl_sha1":pl_sha1,"pl_sha256":digest(pl_source),"en_checksums_sha256":digest(en_checksums),
              "sgjp_sha256":digest(sgjp),"interwiki":{ed:digest(data/f"{ed}.json") for ed in ("en","pl")},
              "prepare_implementation":{name:digest(Path(__file__).with_name(name)) for name in
                 ("run_polish_hybrid_from_dumps.py","stage_direct_xml.py","filter_direct_xml.py","assemble_direct_xml.py",
                  "run_direct_extraction.py","run_polish_direct.py","polish_direct_demonstrative.py",
                  "prepare_polish_transclusion_repair.py","recover_polish_transclusion_parts.py","recover_direct_dependencies.py","audit_direct_transclusions.py")}}
    marker=work/"inputs.json"
    if marker.exists():
        from polish_progress_compat import previous
        old={**identity,"prepare_implementation":previous(identity["prepare_implementation"])}
        if read(marker) not in (identity,old):raise ValueError("Source/preparation inputs changed; use a new work directory")
    else:write(marker,identity)
    pl=work/"pl-staged"
    create_dir(pl,lambda p:stage(pl_source,p,"pl",pl_sha1))
    pm=check_staged(pl/"source.xml.bz2",pl/"manifest.json","pl")
    if pm["source_sha256"]!=identity["pl_sha256"]:raise ValueError("Polish staging original mismatch")
    en_parts=work/"en-parts";en_parts.mkdir(exist_ok=True)
    jobs=[]
    for _,_,sha,name in parts:
        f=en_parts/(name+".fragment.bz2");meta=en_parts/(name+".json")
        if meta.exists():
            info=read(meta)
            if (info["source_sha1"]!=sha or info["source_file"]!=name or info["edition"]!="en" or info["sample_only"] or
                digest(f)!=info["fragment_sha256"]):raise ValueError("EN staging fragment mismatch: "+name)
        else:
            # Without metadata an earlier fragment is uncommitted derived
            # output, never an original file. Regenerate after interruption.
            f.unlink(missing_ok=True)
            jobs.append((en_source/name,f,sha,meta))
    if jobs:
        # Each original split is independent; keep receipt publication in
        # the parent and final assembly in deterministic source order.
        with ProcessPoolExecutor(max_workers=min(workers,len(jobs))) as pool:
            futures={pool.submit(filter_part,src,frag,"en",None,sha):meta for src,frag,sha,meta in jobs}
            for job in as_completed(futures):
                write(futures[job],job.result())
                print(f"Filtered and verified: {futures[job].name}",flush=True)
    en=work/"en-staged"
    def make_assembled(path):
        path.mkdir()
        assemble(en_checksums,en_parts,path/"source.xml.bz2",path/"manifest.json",None,"en")
    create_dir(en,make_assembled)
    em=check_staged(en/"source.xml.bz2",en/"manifest.json","en")
    if em["published_sha1_list_sha256"]!=identity["en_checksums_sha256"]:raise ValueError("English assembly source mismatch")
    for ed,src in (("pl",pl),("en",en)):
        target=work/(ed+"-prepared")
        create_dir(target,lambda p:prepare(src/"source.xml.bz2",src/"manifest.json",p,ed,data/f"{ed}.json"))
        check_prepared(target,src/"source.xml.bz2",src/"manifest.json",ed)
    result=repair(work/"en-prepared",en/"source.xml.bz2",en/"manifest.json",en_source,work/"en-repair",data/"en.json")
    if result["state"]=="waiting_for_original_parts":raise RuntimeError("Original dependency parts unavailable")
    en_final=Path(result["prepared"]) if result["state"]=="prepared_experimental" else work/"en-prepared"
    if prepare_only:return {"state":"prepared","release_ready":False,"pl":str(work/"pl-prepared"),"en":str(en_final),"repair":result}
    return pipeline(work/"pl-prepared",en_final,sgjp,work/"hybrid-generations",workers,chunk_size)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("pl_source","pl_sha1","en_source","en_checksums","sgjp","work"):
        p.add_argument(name,type=str if name=="pl_sha1" else Path)
    p.add_argument("--workers",type=int,default=6)
    p.add_argument("--chunk-size",type=int,default=400)
    p.add_argument("--prepare-only",action="store_true")
    a=p.parse_args()
    print(json.dumps(command(**vars(a)),ensure_ascii=False,indent=2))
