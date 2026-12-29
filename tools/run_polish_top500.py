#!/usr/bin/env python3
"""Check the 500 most frequent alphabetic Polish spellings against a local hybrid build."""
import argparse
from collections import Counter
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import time
import zipfile

from build_hybrid_staging import SCHEMA, exact, folded, suggest
from polish_entry_grammar import SCHEMA as GRAMMAR
from polish_frequency_replay import capture, restore
from polish_progress import live_panel
from run_polish_top100 import EXPECT, find_pair, load, probe, readonly, sha, words as first100

LIST = Path(__file__).with_name("data") / "pl-top500.json"
DIGEST = "988dbd7e24836fe3faee4779f3a0234b747de7ce9b50c95f0f8dad181328be9d"
# One expected reading suffices. Never feed these pairs into the lookup engine.
GROUPS = {
    "być": "jesteś będą były będę jesteśmy byli będziemy będziesz",
    "mieć": "masz mają mamy miał miała", "móc": "mogę mogą możesz możemy",
    "wiedzieć": "wiesz wie", "chcieć": "chce chcę chcesz chcą",
    "zostać": "został została zostały zostało zostanie", "musieć": "muszę musi",
    "robić": "robi", "powiedzieć": "powiedział", "widzieć": "widzę",
    "który": "która którzy których którym której którego którą",
    "taki": "taka takich takiego takim taką", "ten": "tę tą",
    "rok": "lata latach", "osoba": "osób osoby", "dziecko": "dzieci",
    "praca": "pracy pracę", "czas": "czasu czasie", "życie": "życia życiu",
    "miasto": "miasta", "świat": "świata świecie", "kobieta": "kobiety",
    "człowiek": "człowieka", "dzień": "dnia dni", "miejsce": "miejscu miejsca",
    "dwa": "dwóch dwie", "szkoła": "szkoły", "woda": "wody", "minuta": "minut",
}
EXPECTED = {**EXPECT, **{w: [lemma] for lemma, forms in GROUPS.items() for w in forms.split()}}


def words():
    values = load(LIST)["words"]
    if (len(values) != 500 or len(set(values)) != 500 or values[:100] != first100()
            or not all(w.isalpha() for w in values)
            or hashlib.sha256("\n".join(values).encode()).hexdigest() != DIGEST):
        raise ValueError("Unexpected Polish frequency sample")
    return values


def exact_first(query, hits):
    """Candidate ranking within retrieved suggestions. Keep every spelling."""
    key = exact(query.strip())
    return sorted(hits, key=lambda hit: hit != key)


def stats(rows):
    checks = [r for r in rows if r["expected_any"]]
    return {
        "size": len(rows),
        "resolution": dict(Counter(r["resolved"] for r in rows)),
        "first": sum(r["suggestion_rank"] == 1 for r in rows),
        "first_with_exact_priority": sum(r["priority_rank"] == 1 for r in rows),
        "outside_first_20": sum(not r["suggestion_rank"] for r in rows),
        "passed": sum(not r["issues"] for r in rows),
        "lemma_checked": len(checks),
        "lemma_reached": sum("expected_lemma_not_reached" not in r["issues"] for r in checks),
        "unresolved_secondary_targets": sum(r["resolved"] != "unresolved" and
                                            bool(r["unresolved_targets"]) for r in rows),
    }


def evaluate(db, grammar):
    result = probe(db, grammar, words(), expected=EXPECTED)
    result["schema"] = "linguawiki.frequency-test.v2"
    rows = result["cases"]
    for row in rows + result["extra_controls"]:
        w = row["word"]
        hits = suggest(db, w, 20)
        ranked = exact_first(w, hits)
        row["priority_rank"] = ranked.index(w) + 1 if w in ranked else None
        row["ahead"] = hits[:hits.index(w)] if w in hits else hits[:3]
        row["case_variants"] = [s for s in hits if folded(s) == folded(w) and s != w]
        row["unresolved_targets"] = [t for t, editions in row["targets"].items() if not editions]
    result["panels"] = {"first100": stats(rows[:100]), "next400": stats(rows[100:]), "all": stats(rows)}
    return result


def replay(path):
    """Repeat frozen checks with current code. New routes can require the full build."""
    with zipfile.ZipFile(path) as archive:
        item = archive.getinfo("sample.json")
        if item.file_size > 128 * 1024 * 1024:
            raise ValueError("Unexpectedly large sample")
        snapshot = json.loads(archive.read(item))
    with restore(snapshot) as (db, grammar):
        return evaluate(db, grammar)


def run(work, destination):
    start = time.perf_counter()
    hybrid, grammar, info = find_pair(work)
    checked = time.perf_counter()
    with closing(readonly(hybrid)) as db, closing(readonly(grammar)) as g:
        meta = dict(g.execute("SELECT key,value FROM meta"))
        if (meta["hybrid_sha256"] != info["hybrid_sha256"] or meta["schema"] != GRAMMAR or
                db.execute("SELECT value FROM meta WHERE key='schema'").fetchone() != (SCHEMA,)):
            raise ValueError("Unexpected database pair")
        result = evaluate(db, g)
        sample = capture(db, g, result)
    result.update(generation=info["generation"], grammar_sha256=info["database_sha256"],
                  hybrid_sha256=info["hybrid_sha256"], list_sha256=sha(LIST),
                  verification_seconds=round(checked-start, 5),
                  elapsed_before_zip=round(time.perf_counter()-start, 5))
    if destination.exists():
        destination = destination.with_name(destination.stem+"-"+str(time.time_ns())+".zip")
    with zipfile.ZipFile(destination, "x", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("top500.json", json.dumps(result, ensure_ascii=False, indent=2))
        z.writestr("sample.json", json.dumps(sample, ensure_ascii=False, separators=(",", ":")))
        z.writestr("frequency-source.json", LIST.read_bytes())
    with zipfile.ZipFile(destination) as z:
        if z.testzip() or json.loads(z.read("top500.json")) != result:
            raise ValueError("Report validation failed")
    return result, destination


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--work", type=Path, default=Path.home()/"LinguaWiki-local")
    p.add_argument("--report", type=Path, default=Path.home()/"LinguaWiki-top500-relatorio.zip")
    p.add_argument("--replay", type=Path, help="Repeat checks using only a prior Top 500 ZIP")
    args = p.parse_args()
    try:
        start = time.perf_counter()
        with live_panel():
            if args.replay:
                r = replay(args.replay.expanduser())
            else:
                r, dst = run(args.work.expanduser().resolve(), args.report.expanduser().resolve())
        if args.replay:
            print("Reprodução em amostra limitada. O tempo não representa a base completa.")
        s = r["panels"]["all"]
        print(f"Consultas: {r['sample_seconds']:.3f}s | Conferência das flexões: {r['reverse_scan_seconds']:.2f}s")
        print(f"Sem alertas principais: {s['passed']}/500 | Primeira sugestão original: {s['first']}/500")
        print(f"Formas que chegam ao lema esperado: {s['lemma_reached']}/{s['lemma_checked']}")
        print(f"Tempo total: {time.perf_counter()-start:.2f}s")
        if not args.replay:
            print(f"Relatório: {dst} ({dst.stat().st_size/1e6:.2f} MB)")
    except (OSError, ValueError, KeyError, sqlite3.Error, zipfile.BadZipFile) as exc:
        p.exit(1, f"ERROR: {exc}\n")


if __name__ == "__main__":
    main()
