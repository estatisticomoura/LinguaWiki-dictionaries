#!/usr/bin/env python3
"""Attach SGJP grammar to existing Polish records. No downloads or new entries."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import zipfile

from polish_entry_grammar import build
from polish_progress import live_panel, emit, verified_digest
from polish_reference_paradigms import sha
from run_polish_morphology_local import load, run as reference_run, write


def run(work, report_path):
    work=work.expanduser().resolve()
    stage=reference_run(work,work/"morphology-stage14")
    metadata=load(stage/"stage14.json")
    generation=work/"processing/hybrid-generations"/metadata["source_generation"]
    checkpoint=load(generation/"checkpoint.json")
    hybrid=generation/"hybrid.sqlite"
    ref=stage/"sgjp-paradigms.sqlite"
    expected=checkpoint["outputs"]["hybrid.sqlite"]
    if (generation.name!=checkpoint["signature"] or not checkpoint["full_candidate_scope"]
            or verified_digest(hybrid,"Verificação da base híbrida")!=expected):
        raise ValueError("Hybrid identity mismatch")
    if metadata["outputs"][ref.name]!=sha(ref):
        raise ValueError("SGJP reference mismatch")
    modules=["polish_entry_grammar","run_polish_entry_grammar","polish_form_reference_audit",
             "polish_reference_paradigms","polish_reference_reaudit"]
    identity={"generation":generation.name,"stage14":stage.name,
              "implementation":{m:sha(Path(__file__).with_name(m+".py")) for m in modules}}
    key=sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()
    root=work/"entry-grammar"
    root.mkdir(exist_ok=True)
    final=root/key
    if not final.exists():
        with tempfile.TemporaryDirectory(dir=root,prefix=".grammar-") as tmp:
            directory=Path(tmp)
            report=build(hybrid,ref,directory/"grammar.sqlite",expected)
            report.update(identity)
            write(directory/"entry-grammar.json",report)
            write(directory/"checkpoint.json",{"key":key,"report_sha256":sha(directory/"entry-grammar.json")})
            directory.rename(final)
    manifest=load(final/"checkpoint.json")
    data=final/"entry-grammar.json"
    if manifest["key"]!=key or manifest["report_sha256"]!=sha(data):raise ValueError("Report mismatch")
    report=load(data)
    if (report["database_sha256"]!=sha(final/"grammar.sqlite") or report["hybrid_sha256"]!=expected
            or report["ref_sha256"]!=metadata["outputs"][ref.name]):raise ValueError("Grammar mismatch")
    emit("Verificando o relatório")
    if report_path.exists():
        with zipfile.ZipFile(report_path) as z:
            if z.namelist()!=[data.name] or z.read(data.name)!=data.read_bytes():
                raise FileExistsError(f"Use --report with a new filename: {report_path}")
    else:
        with zipfile.ZipFile(report_path,"x",compression=zipfile.ZIP_DEFLATED) as z:
            z.write(data,data.name)
        with zipfile.ZipFile(report_path) as z:
            if z.testzip() is not None:raise ValueError("Invalid report archive")
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work",type=Path,default=Path.home()/"LinguaWiki-local")
    parser.add_argument("--report",type=Path,default=Path.home()/"LinguaWiki-gramatica-relatorio.zip")
    args=parser.parse_args()
    dst=args.report.expanduser().resolve()
    try:
        with live_panel() as panel:
            result=run(args.work,dst)
            panel.draw("Vínculos verificados [########################] 100.0%\n"
                       f"{result['linked_titles']} títulos com tabelas",force=True)
        print(f"Relatório: {dst}")
    except (OSError,ValueError,KeyError,zipfile.BadZipFile) as exc:
        parser.exit(1,f"ERROR: {exc}\n")


if __name__=="__main__":
    main()
