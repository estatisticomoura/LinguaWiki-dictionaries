#!/usr/bin/env python3
"""Read-only coverage audit of source IPA, before any phonetic generation."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from itertools import groupby
import json
from pathlib import Path
import unicodedata
import zipfile

from build_hybrid_staging import decode
from build_dictionary_pack import pronunciations
from polish_progress import live_panel, track
from run_polish_top100 import find_pair, readonly


def unmarked(record):
    # Labels can indicate dialect, historical pronunciation or another notation.
    # Unmarked IPA is a conservative proxy, not a validation of its correctness.
    return {unicodedata.normalize("NFC", ipa.strip().strip("/[]").strip())
            for ipa, labels in pronunciations(record) if not labels and ipa.strip().strip("/[]").strip()}


def audit(db):
    records = defaultdict(Counter)
    titles = defaultdict(Counter)
    examples = defaultdict(list)
    total = db.execute("SELECT count(*) FROM record").fetchone()[0]
    rows = db.execute("""SELECT t.id,t.exact_key,r.edition,r.pos,r.lexical_senses,r.payload
                         FROM title t JOIN record r ON r.title_id=t.id
                         ORDER BY t.id,r.edition,r.ordinal""")
    for _, group in groupby(track(rows, "Cobertura fonética", total), key=lambda r: r[0]):
        entries = []
        for _, word, edition, pos, lexical, blob in group:
            record = decode(blob)
            ipa = unmarked(record)
            other = bool(pronunciations(record))
            entries.append((edition, pos, bool(lexical), ipa, other))
        kind = "single_alphabetic" if word.isalpha() else ("multiword" if any(c.isspace() for c in word) else "other")
        groups = {"all": entries, kind: entries}
        if any(e[2] for e in entries):
            # Count titles with a lexical definition, while measuring IPA
            # across all records, not merely the defining records.
            groups["lexically_defined"] = entries
        for ed in {e[0] for e in entries}:
            groups["edition:" + ed] = [e for e in entries if e[0] == ed]
        for key, subset in groups.items():
            c = titles[key]
            c["total"] += 1
            if any(e[3] for e in subset):
                c["with_unmarked_ipa"] += 1
            elif any(e[4] for e in subset):
                c["labelled_only"] += 1
            else:
                c["no_ipa"] += 1
            if not any(e[3] for e in subset) and len(examples[key]) < 30:
                examples[key].append(word)
        for ed, pos, lexical, ipa, other in entries:
            keys = ["all", "edition:" + ed, "pos:" + pos, kind, ed + ":" + kind]
            if lexical:
                keys.append("lexically_defined")
            for key in keys:
                c = records[key]
                c["total"] += 1
                c["with_unmarked_ipa" if ipa else "labelled_only" if other else "no_ipa"] += 1
                if not ipa:
                    # Orthographic and POS match alone is NOT permission to
                    # transfer IPA (homographs can differ in pronunciation).
                    candidates = set().union(*(e[3] for e in entries if e[0] != ed and e[1] == pos))
                    c["other_edition_single_candidate" if len(candidates) == 1 else
                      "other_edition_multiple_candidates" if candidates else
                      "no_other_edition_candidate"] += 1
    def complete(mapping):
        return {k: {**{n: 0 for n in ("with_unmarked_ipa","labelled_only","no_ipa")}, **v}
                for k, v in sorted(mapping.items())}
    return {"schema": "linguawiki.pronunciation-audit.v1",
            "definition": "Unmarked IPA = IPA without source labels; not certified pronunciation. "
                          "Alternate candidates are diagnostic only; no homograph merge or generated IPA.",
            "title_counts": complete(titles), "record_counts": complete(records),
            "examples_without_unmarked_ipa": dict(examples)}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--work", type=Path, default=Path.home()/"LinguaWiki-local")
    p.add_argument("--report", type=Path, default=Path.home()/"LinguaWiki-pronuncia-relatorio.zip")
    a = p.parse_args()
    with live_panel():
        hybrid, _, info = find_pair(a.work.expanduser().resolve())
        with closing(readonly(hybrid)) as db:
            result = audit(db)
        result.update(generation=info["generation"], hybrid_sha256=info["hybrid_sha256"])
    with zipfile.ZipFile(a.report.expanduser(), "x", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("pronunciation.json", json.dumps(result, ensure_ascii=False, indent=2))
    print("Relatório fonético:", a.report)


if __name__ == "__main__":
    main()
