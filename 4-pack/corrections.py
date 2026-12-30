"""Known mistakes in Wiktionary inflection tables, corrected while a pack is built.

A fix applies only while the source still has exactly the wrong form in that cell, so it
stops acting once Wiktionary is corrected. See docs/CORRECTIONS.md.

    python3 4-pack/corrections.py BASE_PACK.sqlite --language pl

shows how many rules still apply, without building anything. Add --report FILE.csv for the
state of each rule. The ones that need attention come first.
"""
from __future__ import annotations

import argparse
import csv
import json
import sqlite3
import zlib
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path

LANGUAGES = Path(__file__).resolve().parents[1] / 'languages'
FIXED, ADOPTED, CHANGED, MISSING = 'fixed', 'adopted', 'changed', 'entry missing'


def plain(form):
    return form.replace('’', "'").replace('\u00ad', '')


class Corrections:
    def __init__(self, folder=None, language='pl', fill=False):
        """With `fill`, a rule without a wrong form also fills a cell that the table does not have."""
        self.fill = fill
        folder = Path(folder) if folder else LANGUAGES / language
        self.rules = defaultdict(lambda: defaultdict(list))
        self.forms = defaultdict(list)
        self.status = {}
        with open(folder / 'fixes.csv', encoding='utf8', newline='') as stream:
            for n, r in enumerate(csv.DictReader(stream)):
                rule = (n, r['source_form'], r['corrected_form'])
                self.rules[r['edition'], r['title'], r['pos']][frozenset(r['tags'].split())].append(rule)
                self.status[n] = [r, MISSING]
        if (folder / 'second-forms.csv').is_file():
            with open(folder / 'second-forms.csv', encoding='utf8', newline='') as stream:
                for r in csv.DictReader(stream):
                    self.forms[r['edition'], r['title'], r['pos']].append((r['number'], r['case'], r['form']))

    def _note(self, n, status):
        order = (MISSING, CHANGED, ADOPTED, FIXED)
        if order.index(status) > order.index(self.status[n][1]):
            self.status[n][1] = status

    def apply(self, edition, title, pos, record):
        """Correct one decoded entry in place. Returns the words removed and added, or None."""
        cells = self.rules.get((edition, title, pos))
        forms = record.get('forms')
        if not cells or not forms:
            return None
        found = defaultdict(set)
        for f in forms:
            found[frozenset(f.get('tags', []))].add(plain(f['form']))
        replace, extra = {}, []
        for tags, rules in cells.items():
            here = found.get(tags, set())
            for n, wrong, right in rules:
                # "x" may be wrong here only because "x" stands where "y" should be: when
                # that other mistake is gone, "x" is no longer a mistake either.
                before = [w for _, w, r in rules if w and plain(r) == plain(wrong) and w != wrong]
                if not wrong:
                    if (here or self.fill) and plain(right) not in here:
                        extra.append((tags, right))
                        self._note(n, FIXED)
                    elif here:
                        self._note(n, ADOPTED)
                elif plain(wrong) in here and all(plain(w) in here for w in before):
                    replace[tags, plain(wrong)] = right
                    self._note(n, FIXED)
                elif here and (not right or plain(right) in here):
                    self._note(n, ADOPTED)
                else:
                    self._note(n, CHANGED)
        if not replace and not extra:
            return None
        removed, added, out = set(), set(), []
        for f in forms:
            tags = frozenset(f.get('tags', []))
            right = replace.get((tags, plain(f['form'])))
            if right is not None:
                removed.add(f['form'])
                if not right:
                    continue
                f = dict(f, form=right)
                added.add(right)
            out.append(f)
            for item in [x for x in extra if x[0] == tags]:
                extra.remove(item)
                out.append(dict(f, form=item[1]))
                added.add(item[1])
        for tags, right in extra:
            out.append({'form': right, 'tags': sorted(tags)})
            added.add(right)
        record['forms'] = out
        kept = {f['form'] for f in out}
        return removed - kept, added

    def wrong_forms(self, edition, title, pos):
        return {w for rules in self.rules.get((edition, title, pos), {}).values() for _, w, _ in rules if w}

    def second_forms(self, edition, title, pos):
        """Accepted forms (number, case, form) that the entry's own table leaves out."""
        return self.forms.get((edition, title, pos), ())

    def summary(self):
        return dict(Counter(s for _, s in self.status.values()))

    def write_report(self, path):
        with open(path, 'w', encoding='utf8', newline='') as stream:
            out = csv.writer(stream, lineterminator='\n')
            out.writerow(['status', 'edition', 'title', 'pos', 'tags', 'source_form', 'corrected_form', 'reported'])
            rows = sorted(self.status.values(), key=lambda x: (CHANGED, MISSING, ADOPTED, FIXED).index(x[1]))
            out.writerows([status, *rule.values()] for rule, status in rows)


def main(arguments=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('pack', type=Path, help='uncompressed base pack, before the corrections')
    parser.add_argument('--language', default='pl', help='folder in languages/, by default pl')
    parser.add_argument('--report', type=Path, help='also write the state of each rule in this CSV file')
    options = parser.parse_args(arguments)
    if not (LANGUAGES / options.language / 'fixes.csv').is_file():
        parser.error(f'No corrections in languages/{options.language}')
    corrections = Corrections(language=options.language)
    with closing(sqlite3.connect(options.pack.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        for edition, title, pos in list(corrections.rules):
            for blob, start, length in db.execute(
                    '''SELECT b.payload,e.start,e.length FROM title t JOIN entry e ON e.title_id=t.id
                       JOIN block b ON b.id=e.block_id WHERE t.exact_key=? AND e.edition=? AND e.pos=? AND e.senses>0''',
                    (title, edition, pos)).fetchall():
                corrections.apply(edition, title, pos, json.loads(zlib.decompress(blob)[start:start + length]))
    print(json.dumps(corrections.summary(), indent=2))
    if options.report:
        corrections.write_report(options.report)
        print(options.report)


if __name__ == '__main__':
    main()
