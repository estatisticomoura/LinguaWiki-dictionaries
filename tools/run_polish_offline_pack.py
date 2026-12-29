#!/usr/bin/env python3
"""Build and validate a private offline Polish candidate from verified local inputs."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
import hashlib
import json
from pathlib import Path
import random
import shutil
import sqlite3
import tempfile
import time
import zipfile

from build_hybrid_staging import SCHEMA, decode, folded
from polish_entry_grammar import SCHEMA as GRAMMAR, tables_for
from polish_entry_reader import interpret
from polish_offline_pack import FORMAT, candidates, create, entries
from polish_progress import live_panel, phase, track, verified_digest
from run_polish_top100 import find_pair, grammar_checks, readonly, sha
from run_polish_top500 import evaluate, LIST


def access(db, word):
    rows = entries(db, word)
    direct = sorted({e["edition"] for e in rows if e.get("senses")})
    targets = {t for e in rows for t in e.get("targets",[]) if t != word}
    reached = {t:sorted({e["edition"] for e in entries(db,t) if e.get("senses")}) for t in sorted(targets)}
    return {"direct":direct,"targets":reached,"records":len(rows),
            "resolved":"direct" if direct else "via_lemma" if any(reached.values()) else "unresolved"}


def check_panel(db, baseline):
    timings, checks, errors = [], [], []
    sample = baseline["cases"]
    combined = sample+baseline["extra_controls"]
    for old in track(combined,"Consultas no pacote",len(combined),"consultas",10):
        w = old["word"]
        start = time.perf_counter()
        hits = candidates(db,w)
        actual = access(db,w)
        timings.append((time.perf_counter()-start)*1000)
        actual.update(word=w, first=hits[0] if hits else None)
        if (actual["direct"] != old["direct"] or actual["targets"] != old["targets"]
                or actual["records"] != old["entries"] or actual["resolved"] != old["resolved"]
                or (old["entries"] and actual["first"] != w)):
            errors.append(w)
        if not old["entries"]:
            actual["alternatives"] = {h:access(db,h) for h in hits
                                      if folded(h) == folded(w) or h == w+"."}
        checks.append(actual)
    controls = grammar_checks(lambda w: entries(db,w), db)
    if controls != baseline["grammar_controls"]:
        errors.append("grammar")
    panel = checks[:len(sample)]
    timings.sort()
    return {"resolution":dict(Counter(x["resolved"] for x in panel)),
            "first_exact":sum(x["first"]==x["word"] for x in panel),
            "exact_failures":[x for x in panel if x["resolved"]=="unresolved"],
            "grammar_controls":controls,"source_mismatches":errors,
            "lookup_ms_including_extra_controls":{"median":round(timings[len(timings)//2],4),
                                                   "p95":round(timings[int(.95*len(timings))],4)},
            "cases":checks}


def stratified(source, grammar, db):
    # Reproducible reservoir of up to 12 records per edition, POS and lexical status.
    rng = random.Random(500)
    groups, sizes = defaultdict(list), Counter()
    total = db.execute("SELECT count(*) FROM entry").fetchone()[0]
    for rid,ed,pos,lex in track(db.execute("SELECT id,edition,pos,senses>0 FROM entry ORDER BY id"),
                                "Amostra por classe",total):
        key = (ed,pos,lex)
        sizes[key] += 1
        bucket = groups[key]
        if len(bucket) < 12:
            bucket.append(rid)
        else:
            index = rng.randrange(sizes[key])
            if index < 12:
                bucket[index] = rid
    errors = []
    chosen = sorted(rid for bucket in groups.values() for rid in bucket)
    for rid in track(chosen,"Conferência da amostra",len(chosen),step=10):
        ed,payload = source.execute("SELECT edition,payload FROM record WHERE id=?",(rid,)).fetchone()
        targets = [t for t, in source.execute("SELECT target FROM form_evidence WHERE record_id=?",(rid,))]
        old = interpret(decode(payload),ed,targets)
        new = decode(db.execute("SELECT payload FROM entry WHERE id=?",(rid,)).fetchone()[0])
        if (old["definitions"] != [s["definition"] for s in new.get("senses",[])] or
                old["targets"] != new.get("targets",[]) or tables_for(grammar,rid) != tables_for(db,rid)):
            errors.append(rid)
    return {"groups":len(groups),"checked":len(chosen),"mismatches":errors}


def validate(source, grammar, path):
    baseline = evaluate(source,grammar)
    with closing(readonly(path)) as db:
        result = check_panel(db,baseline)
        result["stratified"] = stratified(source,grammar,db)
    result["source_panels"] = baseline["panels"]
    result["source_review"] = baseline["review"]
    # Keep the six exact misses visible. Any new misses require review.
    result["new_primary_failures"] = sorted(set(baseline["review"]) - {"polsce","usa","np","the","of","in"})
    result["validation_passed"] = not (result["new_primary_failures"] or result["source_mismatches"]
                                        or result["stratified"]["mismatches"]
                                        or baseline["panels"]["all"]["lemma_reached"] != 96
                                        or not all(result["grammar_controls"].values()))
    return result


def write_report(report, destination):
    if destination.exists():
        destination = destination.with_name(destination.stem+"-"+str(time.time_ns())+".zip")
    with zipfile.ZipFile(destination,"x",compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("offline-pack.json",json.dumps(report,ensure_ascii=False,indent=2))
    with zipfile.ZipFile(destination) as z:
        if z.testzip() or json.loads(z.read("offline-pack.json")) != report:
            raise ValueError("Report validation failed")
    return destination


def run(work, destination):
    start = time.perf_counter()
    phase(1,4)
    h,g,info = find_pair(work)
    root = work/"offline-packs"
    root.mkdir(parents=True,exist_ok=True)
    modules = ("polish_entry_reader","polish_entry_routes","polish_offline_pack","run_polish_offline_pack",
               "polish_headword_forms","polish_entry_grammar","build_dictionary_pack","build_hybrid_staging",
               "run_polish_top500","run_polish_top100")
    identity = {"format":FORMAT,"generation":info["generation"],"hybrid_sha256":info["hybrid_sha256"],
                "grammar_sha256":info["database_sha256"],"frequency_sha256":sha(LIST),
                "code":{m:sha(Path(__file__).with_name(m+".py")) for m in modules}}
    key = hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()
    final = root/key
    name = "pl-hybrid.sqlite"
    if final.exists():
        report = json.loads((final/"report.json").read_text(encoding="utf8"))
        if report["identity"] != identity or verified_digest(final/name,"Pacote existente") != report["sha256"]:
            raise ValueError("Existing package mismatch. Kept existing files unchanged.")
    else:
        if shutil.disk_usage(root).free < h.stat().st_size + g.stat().st_size:
            raise ValueError("Espaço livre insuficiente para preparar o pacote com segurança.")
        with tempfile.TemporaryDirectory(dir=root,prefix=".building-") as temp:
            directory = Path(temp)
            path = directory/name
            with closing(readonly(h)) as source, closing(readonly(g)) as grammar:
                meta = dict(grammar.execute("SELECT key,value FROM meta"))
                if (meta["hybrid_sha256"] != info["hybrid_sha256"] or meta["schema"] != GRAMMAR or
                        source.execute("SELECT value FROM meta WHERE key='schema'").fetchone() != (SCHEMA,)):
                    raise ValueError("Unexpected database pair")
                metadata = {"identity":json.dumps(identity,sort_keys=True),
                            "attribution":"Wiktionary contributors, pl.wiktionary.org and en.wiktionary.org. Local experimental build.",
                            "grammar_source":"SGJP"}
                for field in ("dictionary_id","source_sha256","license_notice"):
                    if field in meta:
                        metadata["grammar_"+field] = meta[field]
                for edition, provenance in source.execute("SELECT edition,provenance FROM source"):
                    metadata["wiktionary_"+edition] = provenance
                phase(2,4)
                counts = create(source,grammar,path,metadata)
                phase(3,4)
                evaluation = validate(source,grammar,path)
            phase(4,4)
            report = {"identity":identity, "release_ready":False, "counts":counts, "tests":evaluation,
                      "bytes":path.stat().st_size,"sha256":verified_digest(path,"Pacote offline"),
                      "elapsed_seconds":round(time.perf_counter()-start,3)}
            (directory/"report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf8")
            directory.rename(final)
    result = write_report(report,destination)
    phase(0,0)
    return report, final/name, result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--work",type=Path,default=Path.home()/"LinguaWiki-local")
    p.add_argument("--report",type=Path,default=Path.home()/"LinguaWiki-pacote-relatorio.zip")
    args = p.parse_args()
    try:
        with live_panel():
            report,path,dst = run(args.work.expanduser().resolve(),args.report.expanduser().resolve())
    except (OSError,ValueError,KeyError,sqlite3.Error,zipfile.BadZipFile) as exc:
        p.exit(1,f"ERROR: {exc}\n")
    t = report["tests"]
    print(f"Pacote experimental local: {path} ({report['bytes']/1e6:.1f} MB)")
    print(f"Grafia exata em primeiro lugar: {t['first_exact']}/500 | Lemas atendidos: {t['source_panels']['all']['lemma_reached']}/96")
    print(f"Relatório: {dst}")
    if not t["validation_passed"]:
        p.exit(2,"Há divergências para revisar antes da integração.\n")


if __name__ == "__main__":
    main()
