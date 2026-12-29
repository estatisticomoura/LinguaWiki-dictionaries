#!/usr/bin/env python3
"""Recover explicit missing transclusion targets from verified original XML.
Recovered pages are dependency-only; they never expand the candidate title list.
"""
import argparse
import bz2
import gzip
import hashlib
import json
from pathlib import Path
import re

from filter_direct_xml import DEPS, EDITION_DEPS
from polish_direct_sample import digest

PATTERNS=(re.compile(r"Couldn't find the entry \[\[([^\[\]]+)\]\]"),
          re.compile(r'Could not retrieve the page content of "([^"]+)"'),
          re.compile(r"Can't find a Polish section on \[\[([^\[\]]+)\]\]"))


def missing_targets(diagnostics):
    result={}
    for file in diagnostics:
        with gzip.open(file,"rt",encoding="utf-8") as f:
            for line in f:
                page=json.loads(line)
                for error in page.get("diagnostics",{}).get("errors",[]):
                    for pattern in PATTERNS:
                        for title in pattern.findall(str(error.get("msg",""))+"\n"+str(error.get("trace",""))):
                            title=title.split("#",1)[0].replace("_"," ").strip()
                            if title:
                                result.setdefault(title,set()).add(page["title"])
    return {k:sorted(v) for k,v in sorted(result.items())}


def recover(source, manifest, targets, destination):
    from lxml import etree
    m=json.loads(manifest.read_text())
    part=next((p for p in m["source_parts"] if p["source_file"]==source.name),None)
    if not part or digest(source)!=part["source_sha256"]:
        raise ValueError("Original source part does not match registered manifest")
    if destination.exists():
        raise FileExistsError(destination)
    requested=set(json.loads(targets.read_text()))
    found={}
    with bz2.open(source,"rb") as stream,bz2.open(destination,"xb") as out:
        for _,page in etree.iterparse(stream,events=("end",),tag="{*}page",resolve_entities=False,no_network=True):
            title=page.findtext("{*}title")
            if title in requested:
                raw=etree.tostring(page,encoding="utf-8",with_tail=False)
                out.write(raw)
                redirect=page.find("{*}redirect")
                found[title]={"namespace":page.findtext("{*}ns"),"revision_id":page.findtext("{*}revision/{*}id"),
                    "redirect_to":redirect.get("title") if redirect is not None else None,
                    "page_sha256":hashlib.sha256(raw).hexdigest()}
                if found.keys()==requested:break
            page.clear()
            while page.getprevious() is not None:del page.getparent()[0]
    return {"source_file":source.name,"source_sha256":part["source_sha256"],"fragment_sha256":digest(destination),
            "found":found,"missing":sorted(requested-found.keys())}


def augment(xml,manifest,recovered_fragments,output,out_manifest,titles_file=None,main_dependencies=None):
    from lxml import etree
    m=json.loads(manifest.read_text())
    if digest(xml)!=m["sample_sha256"]:
        raise ValueError("Base XML checksum mismatch")
    if output.exists() or out_manifest.exists():raise FileExistsError("Use fresh output")
    base_titles=set(m["anchors"])
    selected=base_titles & set(json.loads(titles_file.read_text())) if titles_file else base_titles
    if not selected:raise ValueError("Empty lexical title set")
    previous=m.get("dependency_recovery",[])
    previous_titles={t for info in previous for t in info["found"]}
    keep_main=set(m.get("main_dependency_titles",[]))
    if main_dependencies:
        requested_main=set(json.loads(main_dependencies.read_text()))
        if not requested_main <= base_titles | keep_main:
            raise ValueError("Main dependency absent in base candidate list; recover from original XML")
        keep_main.update(requested_main-selected)
    keep_main.difference_update(selected)
    recovered={}
    verified=list(previous)
    for fragment,meta in recovered_fragments:
        info=json.loads(meta.read_text())
        if digest(fragment)!=info["fragment_sha256"]:raise ValueError("Recovery fragment checksum mismatch")
        original=next((p for p in m["source_parts"] if p["source_file"]==info["source_file"]),None)
        if not original or original["source_sha256"]!=info["source_sha256"]:raise ValueError("Recovery source mismatch")
        if recovered.keys() & info["found"].keys():raise ValueError("Duplicate recovered page")
        recovered.update(info["found"]);verified.append(info)
    if recovered.keys() & (base_titles | previous_titles | keep_main):raise ValueError("Recovered page already in base XML")
    # Wrap fragments for streaming verification. Root is only a local transport.
    found=set()
    dependencies=set()
    tmp=output.with_name(output.name+".partial")
    try:
        with bz2.open(xml,"rb") as stream,bz2.open(tmp,"wb",compresslevel=3) as out:
            out.write(b'<?xml version="1.0" encoding="UTF-8"?><mediawiki>\n')
            for _,page in etree.iterparse(stream,events=("end",),tag="{*}page",resolve_entities=False,no_network=True):
                title=page.findtext("{*}title");ns=page.findtext("{*}ns")
                if title in selected and ns=="0":
                    found.add(title)
                    out.write(etree.tostring(page,encoding="utf-8",with_tail=False))
                elif ns in DEPS | EDITION_DEPS[m["edition"]] or title in previous_titles or (ns=="0" and title in keep_main):
                    if title in recovered: dependencies.add(title)
                    out.write(etree.tostring(page,encoding="utf-8",with_tail=False))
                page.clear()
                while page.getprevious() is not None:del page.getparent()[0]
            if found!=selected or dependencies:raise ValueError("Missing candidate or duplicate dependency")
            for fragment,meta in recovered_fragments:
                with bz2.open(fragment,"rb") as f:
                    for chunk in iter(lambda:f.read(1024*1024),b""):out.write(chunk)
            out.write(b"</mediawiki>\n")
        tmp.rename(output)
    finally:tmp.unlink(missing_ok=True)
    # Store compact lineage, not all 1.3 million source title strings again.
    result={**m,"schema":"linguawiki.direct-dependency-augmented.v1",
            "sample_only":m.get("sample_only",True) or titles_file is not None,
            "sample_sha256":digest(output),"base_manifest_sha256":digest(manifest),"base_xml_sha256":m["sample_sha256"],
            "anchors":sorted(selected),"strata":{},"dependency_recovery":verified,
            "main_dependency_titles":sorted(keep_main)}
    result["source_parts"]=[{k:v for k,v in p.items() if k!="matched_titles"} for p in m["source_parts"]]
    if titles_file:
        result["requested_titles"]=sorted(set(json.loads(titles_file.read_text())))
        result["missing_titles"]=sorted(set(result["requested_titles"])-selected)
    out_manifest.write_text(json.dumps(result,ensure_ascii=False)+"\n")
    return result


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__);sub=p.add_subparsers(dest="command",required=True)
    t=sub.add_parser("targets");t.add_argument("diagnostics",type=Path,nargs="+");t.add_argument("--output",type=Path,required=True)
    r=sub.add_parser("recover")
    for name in ("source","manifest","targets","destination","metadata"):r.add_argument(name,type=Path)
    a=sub.add_parser("augment")
    for name in ("xml","manifest","output","out_manifest"):a.add_argument(name,type=Path)
    a.add_argument("--fragment",type=Path,nargs=2,action="append",default=[])
    a.add_argument("--titles",type=Path)
    a.add_argument("--main-dependencies",type=Path,help="Base candidate titles to keep as dependency-only in a restricted sample")
    args=p.parse_args()
    if args.command=="targets":
        result=missing_targets(args.diagnostics);args.output.write_text(json.dumps(result,ensure_ascii=False)+"\n")
    elif args.command=="recover":
        result=recover(args.source,args.manifest,args.targets,args.destination)
        args.metadata.write_text(json.dumps(result,ensure_ascii=False)+"\n")
    else:
        result=augment(args.xml,args.manifest,args.fragment,args.output,args.out_manifest,args.titles,args.main_dependencies)
        result={"candidate_count":len(result["anchors"]),"sample_sha256":result["sample_sha256"]}
    print(json.dumps(result,ensure_ascii=False))
