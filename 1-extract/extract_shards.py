#!/usr/bin/env python3
"""Local, sharded XML extraction. Never publish a partial run as a full extract.

Prepare a database once; subprocess workers are isolated and use deterministic
title ranges. Completed shards are verified on resume. No Kaikki inputs.
"""
import argparse
from collections import Counter
import gzip
from importlib import import_module
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor

from language import load
from sample_xml_pl import digest
from run_wiktextract import WX_REV, WTP_REV, SCRIBUNTO_REV, enable_pronoun_template

REVISIONS = {"wiktextract": WX_REV, "wikitextprocessor": WTP_REV, "scribunto": SCRIBUNTO_REV}


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def write_json(path, value):
    tmp = path.with_name(path.name + ".partial")
    tmp.write_text(canonical(value) + "\n", encoding="utf-8")
    tmp.replace(path)


def config_for(edition, db, language="pl"):
    from wikitextprocessor import Wtp
    from wiktextract.config import WiktionaryConfig
    from wiktextract.template_override import template_override_fns
    from wiktextract.wxr_context import WiktextractContext
    config = WiktionaryConfig(dump_file_lang_code=edition, capture_language_codes={language})
    wtp = Wtp(db_path=db, lang_code=edition, extension_tags=config.allowed_html_tags,
              parser_function_aliases=config.parser_function_aliases,
              template_override_funcs=template_override_fns if edition == "en" else {},
              quiet=True, quiet_output=True)
    return WiktextractContext(wtp, config)


def offline(interwiki):
    # Metadata is optional and local. No live MediaWiki or Wikidata lookups.
    import requests
    from wikitextprocessor import interwiki as module
    rows = json.loads(interwiki.read_text()) if interwiki else []
    module.get_interwiki_data = lambda wtp: rows
    from wikitextprocessor import wikidata
    # Wikibase is outside the three lexical/morphological inputs. Return
    # explicit unavailable values and audit every use instead of writing
    # cache rows or making network lookups. The upstream callers already
    # support missing values.
    def unavailable(value):
        def missing(wtp, *args, **kwargs):
            wtp.warning("External Wikidata value unavailable in local extraction", sortid="linguawiki_offline_wikidata")
            return value
        return missing
    wikidata.query_entity_id_for_title = unavailable(None)
    wikidata.get_entity_data = unavailable(None)
    wikidata.query_item_label = unavailable("")
    wikidata.query_item_desc = unavailable("")
    wikidata.statement_query = unavailable("")
    def blocked(*args, **kwargs):
        raise requests.exceptions.ConnectionError("Live requests disabled during local extraction")
    requests.sessions.Session.request = blocked


def read_manifest(xml, manifest, edition):
    m = json.loads(manifest.read_text())
    if m.get("edition", edition) != edition or digest(xml) != m["sample_sha256"]:
        raise ValueError("XML/manifest mismatch")
    titles = m["anchors"] + [t for v in m.get("strata", {}).values() for t in v]
    if not titles or len(set(titles)) != len(titles):
        raise ValueError("Empty or duplicate candidate titles")
    return m, sorted(titles)


def prepare(xml, manifest, work, edition, interwiki=None, language="pl"):
    from importlib.resources import files
    from wiktextract.wiktionary import parse_wiktionary
    m, titles = read_manifest(xml, manifest, edition)
    if work.exists():
        raise FileExistsError(work)
    work.mkdir(parents=True)
    offline(interwiki)
    wxr = config_for(edition, work/"wtp.sqlite", language)
    started = time.monotonic()
    try:
        # Import namespace 100 even in an edition whose default config omits it.
        ns_ids = {0, 10, 828, 100, 110}
        override = files("wiktextract")/"data"/"overrides"/f"{edition}.json"
        parse_wiktionary(wxr, str(xml), 1, True, ns_ids, None,
                         override_folders=[str(override)] if override.exists() else None)
        # WTP normally adds this internal sandbox placeholder on first Lua
        # invocation. Install it during verified DB preparation so workers
        # can remain read-only without disabling any Lua sandbox checks.
        from wikitextprocessor.luaexec import add_empty_sandbox_lua_module
        add_empty_sandbox_lua_module(wxr.wtp)
        # Pinned WTP's get_page canonicalizes underscores into spaces while
        # add_page does not. Reserve the canonical internal title as empty too,
        # so the upstream sandbox guard sees the placeholder when it looks up
        # the underscore spelling. Never replace this with executable code.
        module_ns = wxr.wtp.NAMESPACE_DATA["Module"]
        safe_title = f'{module_ns["name"]}:_sandbox_phase1'
        wxr.wtp.add_page(safe_title.replace("_"," "),module_ns["id"],body="",model="Scribunto")
        wxr.wtp.db_conn.commit()
        wxr.wtp.get_page.cache_clear()
        guard = wxr.wtp.get_page(safe_title,module_ns["id"])
        if guard is None or guard.body != "":
            raise ValueError("Lua sandbox placeholder could not be verified")
        counts = dict(wxr.wtp.db_conn.execute("SELECT namespace_id,count(*) FROM pages GROUP BY namespace_id"))
    finally:
        wxr.wtp.close_db_conn()
        if wxr.thesaurus_db_conn is not None:
            wxr.thesaurus_db_conn.close()
    write_json(work/"titles.json", titles)
    if interwiki:
        write_json(work/"interwiki.json", json.loads(interwiki.read_text()))
    data = {"schema":"linguawiki.direct-sharded-prepare.v1","edition":edition,
            "sample_sha256":m["sample_sha256"], "manifest_sha256":digest(manifest),
            "sample_only":m.get("sample_only",True), "titles_sha256":digest(work/"titles.json"),
            "candidate_count":len(titles), "db_sha256":digest(work/"wtp.sqlite"),
            "interwiki_sha256":digest(work/"interwiki.json") if interwiki else None,
            "namespace_counts":counts, "expected_source_revisions":REVISIONS,
            "elapsed_seconds":round(time.monotonic()-started,3)}
    if language != "pl":
        data["language"] = language
    write_json(work/"prepare.json", data)
    return data


def page_result(wxr, title):
    from wiktextract.page import parse_page
    from wiktextract.wiktionary import check_json_data
    wxr.wtp.start_page(title)
    page = wxr.wtp.get_page(title, 0)
    if page is None or page.body is None or page.redirect_to:
        return [], {"title":title,"status":"missing_source_page","records":0,"diagnostics":{}}
    try:
        rows = parse_page(wxr, title, page.body)
        if any(row.get("lang_code") not in wxr.config.capture_language_codes for row in rows):
            raise ValueError("Record of another language")
        for row in rows:
            check_json_data(wxr, row)
        status = "ok" if rows else "no_polish_records"
    except Exception as e:
        rows, status = [], "exception"
        wxr.wtp.error(f"Extraction failed: {type(e).__name__}: {e}", traceback.format_exc())
    logs = wxr.wtp.to_return()
    # Store all page-local diagnostics, not just the most recent page.
    diagnostics = {k:v for k,v in logs.items() if v}
    for name in ("errors","warnings","debugs","notes","wiki_notices"):
        extra = getattr(wxr.config,name)
        if extra:
            diagnostics.setdefault("schema_"+name, []).extend(extra)
            extra.clear()
    return rows, {"title":title,"status":status,"records":len(rows),"diagnostics":diagnostics}


def shard_paths(work, idx):
    d = work/"shards"
    return [d/f"{idx:06d}{suffix}" for suffix in (".jsonl.gz",".diagnostics.jsonl.gz",".json")]


def verify_shard(work, idx, titles, signature):
    rows, diagnostics, meta = shard_paths(work, idx)
    if not all(p.exists() for p in (rows, diagnostics, meta)):
        return None
    m = json.loads(meta.read_text())
    if (m["signature"] != signature or m["titles_sha256"] != hashlib.sha256(canonical(titles).encode()).hexdigest()
        or m["rows_sha256"] != digest(rows) or m["diagnostics_sha256"] != digest(diagnostics)):
        raise ValueError(f"Shard {idx} provenance mismatch")
    return m


def worker(work, ids, size, signature):
    setup = json.loads((work/"prepare.json").read_text())
    titles = json.loads((work/"titles.json").read_text())
    offline(work/"interwiki.json" if setup["interwiki_sha256"] else None)
    language = setup.get("language", "pl")
    if setup["edition"] == "pl":
        enable_pronoun_template()
    elif setup["edition"] == language and load(language).get("tables"):
        import_module(load(language)["tables"]).install()
    wxr = config_for(setup["edition"], work/"wtp.sqlite", language)
    # The database is a shared, immutable source during workers. Disable write
    # operations after construction to avoid concurrent cache modifications.
    wxr.wtp.db_conn.execute("PRAGMA query_only=ON")
    try:
        for idx in ids:
            subset = titles[idx*size:(idx+1)*size]
            if verify_shard(work,idx,subset,signature):
                continue
            rows, logs, meta = shard_paths(work, idx)
            row_tmp, log_tmp = [p.with_name(p.name+".partial") for p in (rows,logs)]
            status, issues = Counter(), Counter()
            total = 0
            # Explicit close of raw files (GzipFile does not own fileobj).
            with row_tmp.open("wb") as rf, log_tmp.open("wb") as lf:
                with gzip.GzipFile(filename="",mode="wb",fileobj=rf,mtime=0) as rfz, gzip.GzipFile(filename="",mode="wb",fileobj=lf,mtime=0) as lfz:
                    for title in subset:
                        entries, diagnostic = page_result(wxr,title)
                        for row in entries:
                            rfz.write((canonical(row)+"\n").encode())
                        lfz.write((canonical(diagnostic)+"\n").encode())
                        status[diagnostic["status"]] += 1
                        for k,v in diagnostic["diagnostics"].items():
                            issues[k] += len(v)
                        total += len(entries)
            row_tmp.replace(rows); log_tmp.replace(logs)
            write_json(meta, {"signature":signature,"titles_sha256":hashlib.sha256(canonical(subset).encode()).hexdigest(),
                "rows_sha256":digest(rows),"diagnostics_sha256":digest(logs),"status":dict(status),
                "issues":dict(issues),"records":total,"page_count":len(subset)})
            print(f"Shard {idx}: {len(subset)} pages, {total} records",flush=True)
    finally:
        wxr.wtp.close_db_conn()
        if wxr.thesaurus_db_conn is not None:
            wxr.thesaurus_db_conn.close()


def run(work, workers=1, chunk_size=500, max_shards=None):
    setup = json.loads((work/"prepare.json").read_text())
    if workers < 1 or chunk_size < 1 or (max_shards is not None and max_shards < 1):
        raise ValueError("Positive worker/shard counts required")
    if (digest(work/"titles.json") != setup["titles_sha256"] or digest(work/"wtp.sqlite") != setup["db_sha256"]
        or (setup["interwiki_sha256"] and digest(work/"interwiki.json") != setup["interwiki_sha256"])):
        raise ValueError("Prepared source checksums changed")
    titles = json.loads((work/"titles.json").read_text())
    signature = hashlib.sha256(canonical({"prepare":setup,"shard_size":chunk_size,
        "runner":digest(Path(__file__)), "adapter":digest(Path(__file__).with_name("demonstratives_pl.py")),
        "adapter_entry":digest(Path(__file__).with_name("run_wiktextract.py"))}).encode()).hexdigest()
    if tables := setup.get("language") and load(setup["language"]).get("tables"):
        signature = hashlib.sha256((signature + digest(Path(__file__).with_name(tables + ".py"))).encode()).hexdigest()
    (work/"shards").mkdir(exist_ok=True)
    n = (len(titles)+chunk_size-1)//chunk_size
    todo = [i for i in range(n) if verify_shard(work,i,titles[i*chunk_size:(i+1)*chunk_size],signature) is None]
    selected = todo[:max_shards] if max_shards else todo
    start = time.monotonic()
    def invoke(group):
        if group:
            subprocess.run([sys.executable,__file__,"worker",str(work),"--ids",",".join(map(str,group)),
                            "--chunk-size",str(chunk_size),"--signature",signature],check=True)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(invoke,[selected[i::workers] for i in range(workers)]))
    if digest(work/"wtp.sqlite") != setup["db_sha256"]:
        raise ValueError("Prepared DB changed during extraction")
    metas = [verify_shard(work,i,titles[i*chunk_size:(i+1)*chunk_size],signature) for i in range(n)]
    good = [m for m in metas if m is not None]
    counts, issues = Counter(),Counter()
    for m in good:
        counts.update(m["status"]); issues.update(m["issues"])
    report = {"scope":"sample" if setup["sample_only"] else "full_candidate",
              "edition":setup["edition"],"sample_sha256":setup["sample_sha256"],
              "manifest_sha256":setup["manifest_sha256"],"candidate_count":len(titles),
              "finished_shards":len(good),"total_shards":n,"status":dict(counts),"issues":dict(issues),
              "record_count":sum(m["records"] for m in good),"elapsed_seconds_this_run":round(time.monotonic()-start,3),
              "complete":len(good)==n,"expected_source_revisions":REVISIONS,
              "prepare_sha256":digest(work/"prepare.json")}
    write_json(work/"progress.json",report)
    if report["complete"]:
        # In a new language a few odd pages must not throw away hours of work. The report counts them.
        failed = counts["exception"] + counts["missing_source_page"]
        if failed > (len(titles) // 200 if setup.get("language") else 0):
            raise ValueError("Unresolved page failures; inspect shard diagnostics. No finalized output.")
        tmp=work/"direct.jsonl.gz.partial"
        # Concatenated gzip members, deterministic shard order. No uncompressed temp file.
        with tmp.open("wb") as out:
            for i in range(n):
                with shard_paths(work,i)[0].open("rb") as f:
                    for chunk in iter(lambda:f.read(1024*1024),b""):
                        out.write(chunk)
        tmp.replace(work/"direct.jsonl.gz")
        report["output_sha256"]=digest(work/"direct.jsonl.gz")
        write_json(work/"run.json",report)
    return report


if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="command",required=True)
    prep=sub.add_parser("prepare")
    for x in ("xml","manifest","work"): prep.add_argument(x,type=Path)
    prep.add_argument("--edition",choices=("pl","en"),required=True)
    prep.add_argument("--interwiki",type=Path)
    process=sub.add_parser("run"); process.add_argument("work",type=Path)
    process.add_argument("--workers",type=int,default=1);process.add_argument("--chunk-size",type=int,default=500)
    process.add_argument("--max-shards",type=int)
    w=sub.add_parser("worker");w.add_argument("work",type=Path);w.add_argument("--ids",required=True)
    w.add_argument("--chunk-size",type=int,required=True);w.add_argument("--signature",required=True)
    a=p.parse_args()
    if a.command=="prepare": result=prepare(a.xml,a.manifest,a.work,a.edition,a.interwiki)
    elif a.command=="run": result=run(a.work,a.workers,a.chunk_size,a.max_shards)
    else: worker(a.work,[int(i) for i in a.ids.split(",")],a.chunk_size,a.signature);result=None
    if result is not None: print(json.dumps(result,ensure_ascii=False,indent=2))
