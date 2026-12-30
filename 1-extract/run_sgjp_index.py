#!/usr/bin/env python3
"""Reuse a completed local generation; build SGJP paradigm reference.

No new downloads or XML extraction. Produce an independent review bundle;
never modify the original hybrid SQLite or publish an Android pack.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import json
from pathlib import Path
import shutil
import tempfile
import zipfile

from progress_display import emit, live_panel, verified_digest, phase
from sgjp_coverage_pl import export_coverage
from export_report import read_samples
from sgjp_index_pl import build_reference, Reference, sha
from recheck_forms_pl import audit, previews


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path,value):
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")


def run(work,output,steps=3):
    work=work.expanduser().resolve();output=output.expanduser().resolve()
    checkpoints=list((work/"processing/hybrid-generations").glob("*/checkpoint.json"))
    if not checkpoints:raise ValueError("No completed hybrid generation")
    checkpoint=max(checkpoints,key=lambda p:(p.stat().st_mtime_ns,str(p)))
    generation=checkpoint.parent
    ledger=load(checkpoint)
    if (ledger.get("schema")!="linguawiki.hybrid-pipeline-checkpoint.v1" or
            ledger.get("full_candidate_scope") is not True or ledger.get("signature")!=generation.name):
        raise ValueError("Complete generation required")
    source_info=load(work/"source-files.json")["sgjp"]
    sg=(work/source_info["path"]).resolve()
    if work not in sg.parents:raise ValueError("SGJP path must be inside work")
    reference_report=generation/"reference.json"
    if sha(reference_report)!=ledger["outputs"]["reference.json"]:raise ValueError("Reference report checksum mismatch")
    prior=load(reference_report)
    if sha(sg)!=prior["sgjp_sha256"] or prior["sgjp_sha256"]!=source_info["sha256"]:
        raise ValueError("SGJP source identity mismatch")
    output.mkdir(exist_ok=True,parents=True)
    # Separate stage directory and content identity; do not invalidate
    # the verified original preparation/shards or rewrite hybrid.sqlite.
    from hashlib import sha256
    code={n:sha(Path(__file__).with_name(n)) for n in (
          "run_sgjp_index.py","sgjp_index_pl.py","recheck_forms_pl.py",
          "compare_forms_pl.py","headword_forms_pl.py","export_report.py","progress_display.py")}
    def key(implementation):
        return sha256(json.dumps({"generation":ledger["signature"],"code":implementation,
                                 "sgjp":prior["sgjp_sha256"]},sort_keys=True).encode()).hexdigest()
    signature=key(code)
    final=output/signature
    if final.exists():
        emit("Verificando a etapa 14 existente")
        result=load(final/"stage14.json")
        if result.get("source_generation")!=generation.name or key(result["implementation"])!=signature:
            raise ValueError("Stage 14 source mismatch")
        if result["signature"]!=signature or any(sha(final/name)!=digest for name,digest in result["outputs"].items()):
            raise ValueError("Stage 14 checkpoint mismatch")
    else:
        with tempfile.TemporaryDirectory(prefix=".stage14-",dir=output) as temp:
            d=Path(temp)
            phase(1,steps)
            ref_report=build_reference(sg,d/"sgjp-paradigms.sqlite",progress=True,row_count=prior.get("sgjp_rows_scanned"))
            write(d/"sgjp-paradigms.json",ref_report)
            with closing(Reference(d/"sgjp-paradigms.sqlite")) as ref:
                phase(2,steps)
                result=audit(ref,generation/"reference.jsonl",d/"supplementary-evidence.jsonl.gz",
                             ledger["outputs"]["reference.jsonl"],prior["analyses"])
                if result["original_analyses_scanned"]!=prior["analyses"]:
                    raise ValueError("Prior analysis count mismatch")
                result["evidence_sha256"]=sha(d/"supplementary-evidence.jsonl.gz")
                write(d/"supplementary-audit.json",result)
                phase(3,steps)
                if verified_digest(generation/"hybrid.sqlite","Conferência do banco híbrido")!=ledger["outputs"]["hybrid.sqlite"]:
                    raise ValueError("Hybrid database checksum mismatch")
                emit("Preparando as tabelas de exemplo")
                write(d/"paradigm-samples.json",previews(ref,read_samples(generation/"hybrid.sqlite")))
            # The ZIP contains review reports only; preserve large files locally.
            report_names=("sgjp-paradigms.json","supplementary-audit.json","paradigm-samples.json")
            with zipfile.ZipFile(d/"LinguaWiki-morfologia-relatorio.zip","x",compression=zipfile.ZIP_DEFLATED) as z:
                for name in report_names:z.write(d/name,name)
            with zipfile.ZipFile(d/"LinguaWiki-morfologia-relatorio.zip") as z:
                if z.testzip() is not None:raise ValueError("Review ZIP integrity failed")
            names=(*report_names,"sgjp-paradigms.sqlite","supplementary-evidence.jsonl.gz","LinguaWiki-morfologia-relatorio.zip")
            checkpoint14={"schema":"linguawiki.polish-morphology-stage14.v1","signature":signature,
                          "source_generation":ledger["signature"],"release_ready":False,
                          "implementation":code,"outputs":{name:sha(d/name) for name in names}}
            write(d/"stage14.json",checkpoint14)
            d.rename(final)
    phase(0,0)
    return final


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work",type=Path,default=Path.home()/"LinguaWiki-local")
    parser.add_argument("--output",type=Path)
    parser.add_argument("--report",type=Path)
    parser.add_argument("--coverage",action="store_true",help="Compare SGJP headwords with both local editions")
    args=parser.parse_args()
    try:
        name="LinguaWiki-cobertura-relatorio.zip" if args.coverage else "LinguaWiki-morfologia-relatorio.zip"
        dst=(args.report or Path.home()/name).expanduser().resolve()
        work=args.work.expanduser().resolve()
        with live_panel() as panel:
            result=run(work,args.output or work/"morphology-stage14",4 if args.coverage else 3)
            if args.coverage:
                phase(4,4)
                report=export_coverage(work,result,dst)
                phase(0,0)
            else:
                src=result/"LinguaWiki-morfologia-relatorio.zip"
                if dst.exists():
                    if sha(dst)!=sha(src):raise FileExistsError(f"Report already exists: {dst}; use --report with a new name")
                else:
                    with src.open("rb") as reader,dst.open("xb") as writer:
                        shutil.copyfileobj(reader,writer)
            panel.draw("Relatório concluído [########################] 100.0%\nZIP verificado",force=True)
        if args.coverage:
            print("Grafias do SGJP ausentes da base híbrida:",report["spellings"]["absent_from_hybrid"])
        print(f"Relatório: {dst}")
    except (OSError,ValueError,KeyError,zipfile.BadZipFile) as exc:
        parser.exit(1,f"ERROR: {exc}\n")


if __name__=="__main__":
    main()
