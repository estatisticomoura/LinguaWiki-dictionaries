#!/usr/bin/env python3
"""Resume direct PL/EN extraction and produce a verified hybrid staging database.

Prepared work directories must be made from verified XML manifests using
run_direct_extraction.py prepare. No network or release publishing. Full
mode is the default; snapshot mode is explicitly bounded and experimental.
"""
from polish_progress import emit, verified_digest, phase
import argparse
import hashlib
import json
from pathlib import Path
import tempfile

from audit_direct_transclusions import audit as audit_dependencies
from benchmark_hybrid_staging import benchmark
from build_hybrid_staging import build
from collect_direct_shards import collect
from polish_direct_sample import digest
from polish_form_reference_audit import run_disk
from polish_headword_forms import audit as audit_forms
from run_direct_extraction import canonical, run
from repair_direct_empty_polish_pages import repair as repair_empty_pl


FILES=("pl.jsonl.gz","pl.json","pl-original.json","en.jsonl.gz","en.json","forms.jsonl","forms.json",
       "reference.jsonl","reference.json","dependencies.jsonl","dependencies.json",
       "missing-targets.json","hybrid.sqlite","hybrid.json","benchmark.json")
IMPLEMENTATION=("run_polish_hybrid_pipeline.py","collect_direct_shards.py",
    "audit_direct_transclusions.py","polish_headword_forms.py","repair_direct_empty_polish_pages.py",
    "polish_form_reference_audit.py","polish_sgjp_acceleration.py","polish_stage5.py","build_hybrid_staging.py",
    "build_dictionary_pack.py","benchmark_hybrid_staging.py","polish_direct_sample.py")


def write(path,value):
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+"\n")


def verify_completed(path,key):
    ledger=json.loads((path/"checkpoint.json").read_text())
    if ledger["signature"]!=key or set(ledger["outputs"])!=set(FILES):
        raise ValueError("Hybrid checkpoint signature or output list mismatch")
    for name,sha in ledger["outputs"].items():
        if verified_digest(path/name,"Retomada · "+name)!=sha:raise ValueError(f"Hybrid checkpoint checksum mismatch: {name}")
    return ledger


def complete_scope(report,prepare):
    return (not prepare.get("sample_only") and
            report["completed_indices"]==list(range(report["total_shards"])) and
            sum(report["statuses"].values())==prepare["candidate_count"])


def pipeline(pl,en,sgjp,out,workers=4,chunk_size=400,snapshot_only=False,queries=1000):
    if workers<1 or chunk_size<1:raise ValueError("Positive worker and chunk count required")
    if pl.resolve()==en.resolve():raise ValueError("Separate prepared work directories required")
    inputs=[("pl",pl),("en",en)]
    for ed,work in inputs:
        prep=json.loads((work/"prepare.json").read_text())
        if prep["edition"]!=ed:raise ValueError("Wrong prepared edition")
        if not snapshot_only:
            if prep.get("sample_only"):raise ValueError("Full mode requires full candidate sources")
            result=run(work,workers,chunk_size)
            if not result["complete"]:raise ValueError("Extraction incomplete")
    out.mkdir(parents=True,exist_ok=True)
    # Only publish a generation after all stages succeed. Interrupted
    # derived work can be discarded; existing verified extraction shards
    # remain intact and are resumed by the next invocation.
    with tempfile.TemporaryDirectory(prefix=".hybrid-",dir=out) as tmp:
        d=Path(tmp)
        phase(1,7)
        scope={}
        for ed,work in inputs:
            if ed=="pl":
                r=collect(work,chunk_size,d/"pl-original.jsonl.gz",d/"pl-original.json")
                if r["statuses"].get("no_polish_records"):
                    r=repair_empty_pl(work,d/"pl-original.jsonl.gz",d/"pl-original.json",d/"pl.jsonl.gz",d/"pl.json")
                    (d/"pl-original.jsonl.gz").unlink()
                else:
                    (d/"pl-original.jsonl.gz").rename(d/"pl.jsonl.gz")
                    write(d/"pl.json",r)
            else:
                r=collect(work,chunk_size,d/f"{ed}.jsonl.gz",d/f"{ed}.json")
            prep=json.loads((work/"prepare.json").read_text())
            if not snapshot_only and not complete_scope(r,prep):raise ValueError("Full-scope gate failed")
            scope[ed]=r
        impl=Path(__file__).parent
        signature=hashlib.sha256(canonical({"scope":scope,"sgjp_sha256":digest(sgjp),
            "implementation":{name:digest(impl/name) for name in IMPLEMENTATION},
            "queries":queries,"snapshot_only":snapshot_only}).encode()).hexdigest()
        final=out/signature
        if not final.exists():
            # The progress-only release also recognizes its exact predecessor.
            from polish_progress_compat import previous
            old_impl=previous({name:digest(impl/name) for name in IMPLEMENTATION})
            old_key=hashlib.sha256(canonical({"scope":scope,"sgjp_sha256":digest(sgjp),
                "implementation":old_impl,"queries":queries,"snapshot_only":snapshot_only}).encode()).hexdigest()
            if (out/old_key).exists():
                final,signature=out/old_key,old_key
        if final.exists():
            phase(0,0)
            ledger=verify_completed(final,signature)
            emit("Geração anterior verificada")
            return ledger
        phase(2,7)
        records=scope["en"]["records"]
        forms=audit_forms(d/"en.jsonl.gz",d/"forms.jsonl",d/"forms.json",evidence_mode=True,record_count=records)
        phase(3,7)
        run_disk(d/"forms.jsonl",sgjp,d/"reference.jsonl",d/"reference.json",d/"reference-index.sqlite",d/"en.jsonl.gz",
                 analysis_count=forms["analyses"],record_count=records)
        (d/"reference-index.sqlite").unlink()
        phase(4,7)
        emit("Dependências · verificação das fontes")
        audit_dependencies(en,d/"en.jsonl.gz",d/"en.json",d/"dependencies.jsonl",d/"dependencies.json",d/"missing-targets.json")
        phase(5,7)
        emit("SQLite · verificação das fontes")
        value=build(d/"hybrid.sqlite",[(ed,d/f"{ed}.jsonl.gz",d/f"{ed}.json") for ed,_ in inputs],
                    (d/"reference.jsonl",d/"reference.json"))
        write(d/"hybrid.json",value)
        phase(6,7)
        write(d/"benchmark.json",benchmark(d/"hybrid.sqlite",d/"pl.jsonl.gz",d/"en.jsonl.gz",queries))
        phase(7,7)
        ledger={"schema":"linguawiki.hybrid-pipeline-checkpoint.v1","signature":signature,
                "release_ready":False,"full_candidate_scope":all(complete_scope(scope[ed],json.loads((work/"prepare.json").read_text())) for ed,work in inputs),
                "output_directory":str(final.resolve()),"outputs":{name:verified_digest(d/name,"Verificação final · "+name) for name in FILES}}
        write(d/"checkpoint.json",ledger)
        # Atomic directory rename on the same filesystem; prevents a failed
        # derived stage from looking like a usable generation.
        d.rename(final)
        phase(0,0)
        emit("Geração integral concluída" if ledger["full_candidate_scope"] else "Amostra concluída")
        return ledger


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("pl","en","sgjp","out"):p.add_argument(name,type=Path)
    p.add_argument("--workers",type=int,default=4)
    p.add_argument("--chunk-size",type=int,default=400)
    p.add_argument("--snapshot-only",action="store_true",help="Build from completed shards without full-scope claim")
    p.add_argument("--queries",type=int,default=1000)
    args=p.parse_args()
    print(json.dumps(pipeline(args.pl,args.en,args.sgjp,args.out,args.workers,args.chunk_size,args.snapshot_only,args.queries),indent=2))
