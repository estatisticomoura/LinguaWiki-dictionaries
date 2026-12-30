#!/usr/bin/env python3
"""Collect small review artifacts from a completed local Polish build."""
from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
import json
import sqlite3
from pathlib import Path
import zipfile
import zlib

ROOT_REPORTS = ("source-plan.json", "source-files.json", "hardware.json",
                "acceleration.json", "installed-packages.txt", "processing/inputs.json")
GENERATION_REPORTS = ("pl.json", "pl-original.json", "en.json", "forms.json",
                      "reference.json", "dependencies.json", "missing-targets.json",
                      "hybrid.json", "benchmark.json")
SAMPLE_TITLES = ("być", "jestem", "byłem", "byłam", "byliśmy", "byłyśmy",
                 "znać", "znanie", "znania", "znaniu", "dobry", "dobrych",
                 "dobrym", "dom", "domu", "pies", "psa", "kobieta", "kobiet",
                 "ten", "tego", "dwa", "dwóch", "się")


def read_samples(db_path):
    """Read a small, explicitly selected sample without copying the database."""
    samples = {}
    with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        schema = db.execute("SELECT value FROM meta WHERE key='schema'").fetchone()
        if schema != ("linguawiki.hybrid-staging.v1",):
            raise ValueError("Unexpected hybrid database schema")
        for title in SAMPLE_TITLES:
            records = db.execute(
                """SELECT r.id,r.edition,r.ordinal,r.pos,r.payload
                   FROM title t JOIN record r ON r.title_id=t.id
                   WHERE t.exact_key=? ORDER BY r.edition,r.ordinal LIMIT 51""",
                (title,)).fetchall()
            entries = []
            for rid, edition, ordinal, pos, payload in records[:50]:
                evidence = db.execute(
                    """SELECT f.payload,re.payload FROM form_evidence f
                       LEFT JOIN reference_evidence re
                       ON re.record_id=f.record_id AND re.ordinal=f.ordinal
                       WHERE f.record_id=? ORDER BY f.ordinal LIMIT 251""",
                    (rid,)).fetchall()
                entries.append({
                    "edition": edition, "ordinal": ordinal, "pos": pos,
                    "source": json.loads(zlib.decompress(payload)),
                    "evidence_truncated": len(evidence) > 250,
                    "form_evidence": [
                        {"analysis": json.loads(zlib.decompress(form)),
                         "reference": json.loads(zlib.decompress(ref)) if ref is not None else None}
                        for form, ref in evidence[:250]
                    ],
                })
            samples[title] = {"records_truncated": len(records) > 50, "records": entries}
    return {"scope": "selected Polish examples, not a representative accuracy sample",
            "titles": samples}


def export(work, output):
    work = work.expanduser().resolve()
    checkpoints = list((work / "processing" / "hybrid-generations").glob("*/checkpoint.json"))
    if not checkpoints:
        raise ValueError("No completed generation. If processing failed, share the terminal error.")
    checkpoint = max(checkpoints, key=lambda p: (p.stat().st_mtime_ns, str(p)))
    generation = checkpoint.parent
    ledger = json.loads(checkpoint.read_text(encoding="utf-8"))
    if (ledger.get("schema") != "linguawiki.hybrid-pipeline-checkpoint.v1"
        or ledger.get("signature") != generation.name
        or ledger.get("full_candidate_scope") is not True):
        raise ValueError("Latest checkpoint does not confirm full candidate coverage")
    # Validate each small generation report against the completed checkpoint.
    # The multi-gigabyte SQLite is not copied or completely rehashed here.
    contents = {"generation/checkpoint.json": checkpoint.read_bytes()}
    for name in GENERATION_REPORTS:
        data = (generation / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != ledger["outputs"].get(name):
            raise ValueError(f"Checkpoint report checksum mismatch: {name}")
        contents["generation/" + name] = data
    for name in ROOT_REPORTS:
        path = work / name
        if path.is_file():
            contents["run/" + name] = path.read_bytes()
    hybrid = json.loads(contents["generation/hybrid.json"])
    db = generation / "hybrid.sqlite"
    if (hybrid.get("sha256") != ledger["outputs"].get("hybrid.sqlite")
        or hybrid.get("bytes") != db.stat().st_size
        or hybrid.get("integrity") != "ok" or hybrid.get("foreign_key_violations") != 0):
        raise ValueError("Hybrid database manifest or size mismatch")
    contents["entry-samples.json"] = json.dumps(
        read_samples(db), ensure_ascii=False, indent=2).encode("utf-8")
    output = output.expanduser().resolve()
    with zipfile.ZipFile(output, "x", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in sorted(contents.items()):
            archive.writestr(name, data)
    with zipfile.ZipFile(output) as archive:
        if archive.testzip() is not None:
            raise ValueError("Review ZIP integrity check failed")
    print(f"Generation: {generation.name}")
    print(f"Review ZIP: {output} ({output.stat().st_size:,} bytes)")
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, default=Path.home()/"LinguaWiki-local")
    parser.add_argument("--output", type=Path, default=Path.home()/"LinguaWiki-relatorio.zip")
    args = parser.parse_args()
    try:
        export(args.work, args.output)
    except (OSError, ValueError, KeyError, sqlite3.Error) as exc:
        parser.exit(1, f"ERROR: {exc}\n")


if __name__ == "__main__":
    main()
