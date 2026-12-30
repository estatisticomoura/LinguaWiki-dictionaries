#!/usr/bin/env python3
"""Measure the engine, propose missing forms and list suspect source forms.

python3 3-inflect/propose_forms.py --pack PACK.sqlite --supplement supplement.csv --words WORDS.txt --out FOLDER

Writes proposals to separate files. It never changes the pack, the app or Wiktionary.
"""
from __future__ import annotations

import argparse
import csv
import importlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from core import evaluate, held_out, homograph_conflicts, suspects


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--pack', type=Path, required=True, help='uncompressed .sqlite pack')
    parser.add_argument('--supplement', type=Path, help='supplement.csv made for that pack')
    parser.add_argument('--words', type=Path, help='optional extra headwords, one per line (word or word/FLAGS)')
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--language', default='pl', help='uses nouns_CODE.py and read_nouns_CODE.py')
    args = parser.parse_args()
    language = importlib.import_module('nouns_' + args.language)
    reader = importlib.import_module('read_nouns_' + args.language)
    args.out.mkdir(parents=True, exist_ok=True)

    entries = list(reader.nouns(args.pack, language.Nouns))
    if args.supplement:
        reader.add_supplement(entries, args.supplement, language.Nouns)
    extra = []
    if args.words:
        extra = [line.strip().split('/')[0] for line in args.words.open(encoding='utf8')]
    engine = language.Nouns(entries, extra)

    report = {'nouns': len(entries), 'training_words': len(engine.model.words)}
    single = [e for e in entries if ' ' not in e.lemma and not language.paradigms(e.lemma) and language.noun_class(e)
              and not e.tags & (language.NOT_STANDARD | {'plural', 'indeclinable'})
              and e.lemma.isalpha() and e.lemma.islower()]
    phrases = [e for e in entries if ' ' in e.lemma and not e.tags & (language.NOT_STANDARD | {'plural', 'indeclinable'})]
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
            if len(e.known.keys() & set(language.SLOTS)) < len(language.SLOTS):
                proposals[e.id] = engine.propose(e)
            together[e.lemma, e.edition].append(e)
        for group in together.values():
            if len(group) > 1:
                tables = [{s: set(e.known.get(s, ())) | set(proposals.get(e.id, [{}])[0].get(s, ()))
                           for s in language.SLOTS if s in e.known or s in proposals.get(e.id, [{}])[0]} for e in group]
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
            records_out.writerow([e.id, e.lemma, e.edition, state, method, len(cells), language.plural_note(e, cells)])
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
