#!/usr/bin/env python3
"""Retry empty PL extraction pages after a narrow source-format normalization.

Original XML, prepared DB, shard metadata and original streams remain
unchanged. Only exact orphan bold markers before the Polish 'similar'
hatnote are removed; every recovered row is re-extracted by pinned code.
No linguistic content is inferred.
"""
import argparse
from collections import Counter
import gzip
import hashlib
import json
from pathlib import Path
import re
import shutil

from polish_direct_sample import digest
from run_direct_extraction import canonical,config_for,enable_pronoun_template,offline,shard_paths,verify_shard

ORPHAN=re.compile(r"\A'''(?=\{\{podobne\|[^{}\n]+\}\}\r?\n==)")


def normalize(body):
    return ORPHAN.sub("",body,count=1)


def repair(work,source,report,output,out_report):
    if any(p.exists() for p in (output,out_report)):raise FileExistsError("Use fresh output paths")
    original=json.loads(report.read_text())
    prep=json.loads((work/"prepare.json").read_text())
    if (original["edition"]!="pl" or prep["edition"]!="pl" or
        original["prepare_sha256"]!=digest(work/"prepare.json") or original["output_sha256"]!=digest(source) or
        prep["db_sha256"]!=digest(work/"wtp.sqlite") or prep["titles_sha256"]!=digest(work/"titles.json")):
        raise ValueError("Original source/snapshot mismatch")
    expected=original["statuses"].get("no_polish_records",0)
    if not expected:raise ValueError("No empty pages require repair")
    # Verify committed shard diagnostics against the snapshot signature.
    titles=json.loads((work/"titles.json").read_text());size=original["chunk_size"]
    empty=[]
    for idx in original["completed_indices"]:
        m=verify_shard(work,idx,titles[idx*size:(idx+1)*size],original["signature"])
        if not m:raise ValueError("Missing committed shard")
        if m["status"].get("no_polish_records",0):
            with gzip.open(shard_paths(work,idx)[1],"rt",encoding="utf8") as f:
                for line in f:
                    row=json.loads(line)
                    if row["status"]=="no_polish_records":
                        if row["title"] not in titles[idx*size:(idx+1)*size] or row["records"]:
                            raise ValueError("Invalid empty-page diagnostic")
                        empty.append(row["title"])
    if len(empty)!=expected or len(set(empty))!=expected:raise ValueError("Empty-page count mismatch")
    from wiktextract.page import parse_page
    from wiktextract.wiktionary import check_json_data
    offline(work/"interwiki.json" if prep["interwiki_sha256"] else None)
    enable_pronoun_template();wxr=config_for("pl",work/"wtp.sqlite")
    wxr.wtp.db_conn.execute("PRAGMA query_only=ON")
    repaired=[];unresolved=[];added=0
    tmp=output.with_name(output.name+".partial")
    try:
        with tmp.open("xb") as raw:
            with source.open("rb") as f:shutil.copyfileobj(f,raw)
            with gzip.GzipFile(filename="",mode="wb",fileobj=raw,mtime=0) as out:
                for title in empty:
                    wxr.wtp.start_page(title)
                    page=wxr.wtp.get_page(title,0)
                    if page is None or not page.body or page.redirect_to:
                        unresolved.append(title);continue
                    body=normalize(page.body)
                    if body==page.body:
                        unresolved.append(title);continue
                    rows=parse_page(wxr,title,body)
                    if not rows or any(r.get("lang_code")!="pl" or r.get("word")!=title for r in rows):
                        unresolved.append(title);continue
                    for row in rows:
                        check_json_data(wxr,row)
                        out.write((canonical(row)+"\n").encode())
                    added+=len(rows)
                    repaired.append({"title":title,"rule":"remove orphan leading triple-apostrophe before standalone podobne hatnote",
                        "original_body_sha256":hashlib.sha256(page.body.encode()).hexdigest(),
                        "normalized_body_sha256":hashlib.sha256(body.encode()).hexdigest(),
                        "records":len(rows),"diagnostics":wxr.wtp.to_return()})
        if prep["db_sha256"]!=digest(work/"wtp.sqlite"):raise ValueError("Prepared DB changed")
        tmp.replace(output)
    finally:
        wxr.wtp.close_db_conn()
        if wxr.thesaurus_db_conn is not None:wxr.thesaurus_db_conn.close()
        tmp.unlink(missing_ok=True)
    statuses=Counter(original["statuses"]);statuses["ok"]+=len(repaired);statuses["no_polish_records"]-=len(repaired)
    result={**original,"release_ready":False,"records":original["records"]+added,
            "statuses":{k:v for k,v in statuses.items() if v},"output_sha256":digest(output),
            "empty_page_repair":{"implementation_sha256":digest(Path(__file__)),"original_stream_sha256":digest(source),
             "original_report_sha256":digest(report),"original_statuses":original["statuses"],
             "repaired":repaired,"unresolved":unresolved}}
    out_report.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n")
    return result


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("work","source","report","output","out_report"):p.add_argument(name,type=Path)
    a=p.parse_args()
    print(json.dumps(repair(**vars(a)),ensure_ascii=False,indent=2))
