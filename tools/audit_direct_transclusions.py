#!/usr/bin/env python3
"""Find explicit Polish sense transclusions and missing target pages.

References are page-level source evidence, not reconstructed definitions.
Intentionally only parse simple, standalone named templates; leave nested
or unfamiliar syntax to the extractor and its diagnostics.
"""
from polish_progress import track
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import sqlite3

from build_dictionary_pack import records
from polish_direct_sample import digest
from build_hybrid_staging import verify_snapshot

HEADING=re.compile(r"^(={2,6})\s*([^=]+?)\s*\1\s*$")
REFERENCE=re.compile(r"^#\s*\{\{(tcl|transclude sense|transclude)\|pl\|([^{}|\[\]\n]+)((?:\|[^{}|\[\]\n]+)*)\}\}\s*$")
POS={"Proper noun":"name","Noun":"noun","Verb":"verb","Adjective":"adj","Adverb":"adv",
     "Pronoun":"pron","Preposition":"prep","Interjection":"intj","Numeral":"num"}
TOKEN=re.compile(r"\{\{(?:tcl|transclude sense|transclude)\|pl\|")


def references(body,word=None):
    stack=[];polish=False;unsupported=0;refs=[]
    for line_number,line in enumerate(body.splitlines(),1):
        heading=HEADING.fullmatch(line)
        if heading:
            level=len(heading[1]);name=heading[2]
            if level==2:polish=name=="Polish";stack=[]
            elif polish:
                stack=[(l,n) for l,n in stack if l<level]+[(level,name)]
            continue
        if not polish or not TOKEN.search(line):continue
        match=REFERENCE.fullmatch(line)
        if not match:
            unsupported+=1;continue
        template,target,params=match.groups()
        target=target.strip().replace("_"," ")
        if not target or "#" in target or target.startswith("@"):
            unsupported+=1;continue
        args=params.lstrip("|").split("|") if params else []
        if any("=" not in x for x in args):
            unsupported+=1;continue
        pairs=[tuple(x.split("=",1)) for x in args]
        if len(dict(pairs))!=len(pairs):
            unsupported+=1;continue
        opts=dict(pairs)
        if not opts.get("id") or "pagename" in opts:
            unsupported+=1;continue
        if target=="+":
            if not word:
                unsupported+=1;continue
            target=word
        pos=next((POS[n] for _,n in reversed(stack) if n in POS),None)
        refs.append({"template":template,"target":target,"parameters":opts,"pos_hint":pos,
                     "section_path":[n for _,n in stack],"line_number":line_number,
                     "raw_source":line})
    return refs,unsupported


def audit(work,source,snapshot,output,report,targets):
    if len({p.resolve() for p in (source,snapshot,output,report,targets)})!=5:
        raise ValueError("Distinct file paths required")
    if any(p.exists() for p in (output,report,targets)):raise FileExistsError("Use fresh output paths")
    meta=verify_snapshot(source,snapshot,"en")
    prepare=work/"prepare.json";db_path=work/"wtp.sqlite"
    prep=json.loads(prepare.read_text())
    if prep.get("edition")!="en" or digest(prepare)!=meta["prepare_sha256"] or digest(db_path)!=prep["db_sha256"]:
        raise ValueError("Prepared source mismatch")
    counts=Counter();missing={};seen=set()
    # Select missing-gloss pages, not individual senses, to avoid false
    # attribution across etymologies/homographs. The set is exception-only.
    for row in track(records(source,"pl"),"Dependências · seleção",meta["records"]):
        if not row.get("senses") or any(not s.get("glosses") for s in row["senses"]):
            seen.add(row["word"])
    with sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro&immutable=1",uri=True) as db,output.open("x",encoding="utf8") as out:
        for word in track(sorted(seen),"Dependências · auditoria",len(seen),"páginas"):
            page=db.execute("SELECT body FROM pages WHERE namespace_id=0 AND title=?",(word,)).fetchone()
            if not page or not page[0]:
                counts["source_page_unavailable"]+=1;continue
            refs,unsupported=references(page[0],word)
            counts["unsupported_syntax"]+=unsupported
            for ref in refs:
                target=db.execute("SELECT redirect_to FROM pages WHERE namespace_id=0 AND title=?",(ref["target"],)).fetchone()
                status=("target_missing" if target is None else "target_redirect" if target[0] else "target_present_unresolved")
                counts[status]+=1
                if status=="target_missing":missing.setdefault(ref["target"],set()).add(word)
                out.write(json.dumps({"word":word,"status":status,"target_redirect":target[0] if target else None,
                    "source_body_sha256":hashlib.sha256(page[0].encode()).hexdigest(),**ref},ensure_ascii=False)+"\n")
    targets.write_text(json.dumps({k:sorted(v) for k,v in sorted(missing.items())},ensure_ascii=False,indent=2)+"\n")
    result={"schema":"linguawiki.direct-transclusion-audit.v1","release_ready":False,
            "scope":"standalone explicit references on pages with at least one missing gloss; not a count of all missing definitions",
            "source_sha256":digest(source),"prepare_sha256":digest(prepare),"pages_checked":len(seen),
            "counts":dict(counts),"unique_missing_targets":len(missing),"evidence_sha256":digest(output),
            "targets_sha256":digest(targets)}
    report.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n")
    return result


def preflight(work,output,report,targets):
    """Audit simple explicit targets before expensive full extraction.

    This scans the prepared DB, including any dependency-only main pages.
    Never assume a recognized reference proves a missing rendered gloss.
    """
    if any(p.exists() for p in (output,report,targets)):raise FileExistsError("Use fresh output paths")
    prepare=work/"prepare.json";db_path=work/"wtp.sqlite"
    prep=json.loads(prepare.read_text())
    if prep.get("edition")!="en" or digest(db_path)!=prep["db_sha256"]:
        raise ValueError("Prepared English DB mismatch")
    counts=Counter();missing={};pages=0
    with sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro&immutable=1",uri=True) as db,output.open("x",encoding="utf8") as out:
        rows=db.execute("""SELECT title,body FROM pages WHERE namespace_id=0 AND
           (instr(body,'{{tcl|pl|')>0 OR instr(body,'{{transclude sense|pl|')>0
            OR instr(body,'{{transclude|pl|')>0) ORDER BY title""")
        for word,body in rows:
            refs,unsupported=references(body,word);pages+=1
            counts["unsupported_syntax"]+=unsupported
            for ref in refs:
                target=db.execute("SELECT redirect_to FROM pages WHERE namespace_id=0 AND title=?",(ref["target"],)).fetchone()
                status=("target_missing" if target is None else "target_redirect" if target[0] else "target_present_unresolved")
                counts[status]+=1
                if status=="target_missing":missing.setdefault(ref["target"],set()).add(word)
                out.write(json.dumps({"word":word,"status":status,"target_redirect":target[0] if target else None,
                    "source_body_sha256":hashlib.sha256(body.encode()).hexdigest(),**ref},ensure_ascii=False)+"\n")
    targets.write_text(json.dumps({k:sorted(v) for k,v in sorted(missing.items())},ensure_ascii=False,indent=2)+"\n")
    result={"schema":"linguawiki.direct-transclusion-preflight.v1","release_ready":False,
            "scope":"simple explicit Polish sense transclusions in prepared main-namespace pages; not rendered gloss coverage",
            "prepare_sha256":digest(prepare),"pages_with_tokens_checked":pages,"counts":dict(counts),
            "unique_missing_targets":len(missing),"evidence_sha256":digest(output),"targets_sha256":digest(targets)}
    report.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n")
    return result


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="command",required=True)
    a=sub.add_parser("audit")
    for name in ("work","source","snapshot","output","report","targets"):a.add_argument(name,type=Path)
    b=sub.add_parser("preflight")
    for name in ("work","output","report","targets"):b.add_argument(name,type=Path)
    a=p.parse_args()
    result=preflight(a.work,a.output,a.report,a.targets) if a.command=="preflight" else audit(a.work,a.source,a.snapshot,a.output,a.report,a.targets)
    print(json.dumps(result,indent=2))
