#!/usr/bin/env python3
"""Measure the engine, propose missing forms and list suspect source forms.

python3 tools/inflection/run.py --pack pl-hybrid.sqlite --supplement fontes.csv --out ~/LinguaWiki-local/inflection

Writes proposals to separate files. It never changes the pack, the app or Wiktionary.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from core import evaluate, held_out, homograph_conflicts, suspects
from pack import add_supplement, nouns
import polish


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--pack', type=Path, required=True, help='uncompressed .sqlite pack')
    parser.add_argument('--supplement', type=Path, help='fontes.csv of the coverage already shipped')
    parser.add_argument('--words', type=Path, help='optional extra headwords, one per line (word or word/FLAGS)')
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    entries = list(nouns(args.pack, polish.PolishNouns))
    if args.supplement:
        add_supplement(entries, args.supplement, polish.PolishNouns)
    extra = []
    if args.words:
        extra = [line.strip().split('/')[0] for line in args.words.open(encoding='utf8')]
    engine = polish.PolishNouns(entries, extra)

    report = {'nouns': len(entries), 'training_words': len(engine.model.words)}
    single = [e for e in entries if ' ' not in e.lemma and not polish.paradigms(e.lemma) and polish.noun_class(e)
              and not e.tags & (polish.NOT_STANDARD | {'plural', 'indeclinable'})
              and e.lemma.isalpha() and e.lemma.islower()]
    phrases = [e for e in entries if ' ' in e.lemma and not e.tags & (polish.NOT_STANDARD | {'plural', 'indeclinable'})]
    for name, group, minimum in (('outside_SGJP', single, engine.complete), ('expressions', phrases, 6)):
        for half in (False, True):
            result, _ = evaluate([e for e in group if held_out(e.lemma) == half], engine.blind, minimum)
            report[f"{name}_{'reserved' if half else 'development'}"] = result

    status, methods, before = Counter(), Counter(), 0
    with (args.out / 'cells.csv').open('w', newline='', encoding='utf8') as c, \
            (args.out / 'records.csv').open('w', newline='', encoding='utf8') as r:
        cells_out, records_out = csv.writer(c), csv.writer(r)
        cells_out.writerow(['id', 'lemma', 'edition', 'number', 'case', 'form', 'method', 'asterisk'])
        records_out.writerow(['id', 'lemma', 'edition', 'status', 'method', 'new_cells', 'plural'])
        # The app shows homographs of one edition in a single table.
        proposals, together = {}, defaultdict(list)
        for e in entries:
            if len(e.known.keys() & set(polish.SLOTS)) < len(polish.SLOTS):
                proposals[e.id] = engine.propose(e)
            together[e.lemma, e.edition].append(e)
        for group in together.values():
            if len(group) > 1:
                tables = [{s: set(e.known.get(s, ())) | set(proposals.get(e.id, [{}])[0].get(s, ()))
                           for s in polish.SLOTS if s in e.known or s in proposals.get(e.id, [{}])[0]} for e in group]
                if homograph_conflicts(tables):
                    for e in group:
                        if e.id in proposals and proposals[e.id][0]:
                            proposals[e.id] = {}, 'homograph', proposals[e.id][2], proposals[e.id][3]
        for e in entries:
            if e.id not in proposals:
                before += 1
                continue
            cells, state, method, generated = proposals[e.id]
            status[state] += 1
            methods[method] += bool(cells)
            records_out.writerow([e.id, e.lemma, e.edition, state, method, len(cells), polish.plural_note(e, cells)])
            for (number, case), forms in sorted(cells.items()):
                for form in sorted(forms):
                    cells_out.writerow([e.id, e.lemma, e.edition, number, case, form, method, int(generated)])
    report.update(complete_before=before, status=dict(status), methods=dict(methods))

    found = Counter()
    with (args.out / 'suspects.csv').open('w', newline='', encoding='utf8') as stream:
        writer = csv.writer(stream)
        writer.writerow(['id', 'lemma', 'edition', 'number', 'case', 'source_form', 'expected_form', 'kind', 'method'])
        for e, (number, case), form, expected, kind, method in suspects(entries, engine.blind):
            found[e.edition, kind] += 1
            writer.writerow([e.id, e.lemma, e.edition, number, case, form, expected, kind, method])
    report['suspects'] = {f'{a} {b}': n for (a, b), n in sorted(found.items())}
    (args.out / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf8')
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
