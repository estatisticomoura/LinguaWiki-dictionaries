#!/usr/bin/env python3
"""Build a compact pack from a published linguawiki.pl-blocks.v1 pack.

python3 4-pack/build_pack.py --pack PACK.sqlite --supplement supplement.csv \\
    --engine ENGINE_FOLDER [--plural plural.csv] --out dictionary.sqlite

Article text is copied byte for byte, except for the entries listed in languages/CODE.
Only the way words, links and tables are indexed changes. The noun supplement becomes part
of the pack. The source files are never modified. See docs/PACK-FORMAT.md and
docs/CORRECTIONS.md.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sqlite3
import sys
import zlib
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from itertools import groupby, islice
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from corrections import Corrections, plain

SCHEMA = 'linguawiki.compact.v1'
SOURCE = 'linguawiki.pl-blocks.v1'
CHUNK = 64 * 1024
FOLD = str.maketrans('ąćęłńóśźż', 'acelnoszz')
NUMBERS = ('singular', 'plural')
CASES = ('nominative', 'genitive', 'dative', 'accusative', 'instrumental', 'locative', 'vocative')
NO_PLURAL = 1
# Origins in supplement.csv that apply a rule instead of quoting a source.
RULES = ('rule:', 'identity:', 'family:')


def varint(n):
    out = bytearray()
    while n > 127:
        out.append(n & 127 | 128)
        n >>= 7
    out.append(n)
    return bytes(out)


def marks(key):
    """One character per Polish letter: its UTF-16 position, plus one for ż."""
    out, position = [], 0
    for c in key:
        if c in 'ąćęłńóśźż':
            out.append(chr(0x30 + 2 * position + (c == 'ż')))
        position += 2 if ord(c) > 0xffff else 1
    return ''.join(out)


def shorten(word, lemma):
    """The lemma as 'characters shared with the word' + the rest."""
    n = 0
    while n < min(len(word), len(lemma), 90) and word[n] == lemma[n] and ord(word[n]) < 0xd800:
        n += 1
    return chr(0x21 + n) + lemma[n:]


def load_supplement(path, engine, plural):
    """{record: [(number, case, form, usage, inferred)]}, {form: lemmas}, records without plural."""
    forms, reverse, single = defaultdict(set), defaultdict(set), set()

    def add(record, lemma, number, case, form, usage, inferred):
        forms[record].add((number, case, form, usage, inferred))
        reverse[form].add(lemma)

    with open(path, encoding='utf8', newline='') as stream:
        for r in csv.DictReader(stream):
            add(int(r['id']), r['lema'], r['numero'], r['caso'], r['forma'], r['uso'],
                r['origem'].startswith(RULES))
    if engine:
        cases, numbers = {}, dict(sg='singular', pl='plural')
        for case in CASES:
            cases['inst' if case == 'instrumental' else case[:3]] = case
        with open(engine / 'cells.csv', encoding='utf8', newline='') as stream:
            for r in csv.DictReader(stream):
                add(int(r['id']), r['lemma'], numbers[r['number']], cases[r['case']], r['form'], '',
                    r['asterisk'] == '1')
        with open(engine / 'records.csv', encoding='utf8', newline='') as stream:
            single |= {int(r['id']) for r in csv.DictReader(stream) if r['plural'] == 'none in source'}
    if plural:
        with open(plural, encoding='utf8', newline='') as stream:
            single |= {int(r['id']) for r in csv.DictReader(stream)
                       if r['marca_no_xml'] == 'sem plural segundo a fonte (blm)'}
    single -= {i for i, rows in forms.items() if any(r[0] == 'plural' for r in rows)}
    return forms, reverse, single


def correct(src, corrections, forms, reverse):
    """{entry: corrected text}, {form entries left without any meaning}, {entry: corrected gaps}.

    Updates the supplement."""
    changed, gone, gaps = {}, set(), {}

    def entries(title, columns='e.id'):
        return src.execute(f'''SELECT {columns} FROM title t JOIN entry e ON e.title_id=t.id
            JOIN block b ON b.id=e.block_id WHERE t.exact_key=?''', (title,)).fetchall()

    def text(blob, start, length):
        return json.loads(zlib.decompress(blob)[start:start + length])

    def dump(record):
        return json.dumps(record, ensure_ascii=False).encode()

    words = defaultdict(set)
    for edition, title, pos in [*corrections.rules, *corrections.forms]:
        words[title].add((edition, pos))
    for title, keys in words.items():
        records, removed, removed_here, cells = [], set(), set(), set()
        for i, edition, pos, senses, blob, start, length in entries(
                title, 'e.id,e.edition,e.pos,e.senses,b.payload,e.start,e.length'):
            record = text(blob, start, length)
            before = {f['form'] for f in record.get('forms', [])}
            if senses and (edition, pos) in keys:
                result = corrections.apply(edition, title, pos, record)
                if result:
                    changed[i] = dump(record)
                    removed |= result[0]
                    removed_here |= {w for w in before if w in corrections.wrong_forms(edition, title, pos)}
                    for form in result[1]:
                        if pos != 'verb' or ' ' not in form:
                            reverse[form].add(title)
            source = {(n, c, plain(f['form'])) for f in record.get('forms', []) for n in NUMBERS for c in CASES
                      if n in f.get('tags', []) and c in f.get('tags', [])}
            row = src.execute('SELECT p.payload FROM link l JOIN paradigm p ON p.id=l.paradigm WHERE l.record_id=?',
                              (i,)).fetchone()
            linked = set()
            for form, tag, *_ in json.loads(zlib.decompress(row[0])) if row else ():
                parts = tag.split(':')
                if parts[0] == 'subst':
                    linked |= {(n, c, plain(form)) for n in NUMBERS for c in CASES
                               if dict(singular='sg', plural='pl')[n] in parts[1].split('.')
                               and ('inst' if c == 'instrumental' else c[:3]) in parts[2].split('.')}
            linked |= {(n, c, plain(f)) for n, c, f, *_ in forms.get(i, ())}
            records.append((i, edition, pos, senses, source, linked))
            cells |= {plain(f['form']) for f in record.get('forms', [])} | {x[2] for x in linked}
        for edition, pos in keys:
            mine = [r for r in records if r[1:3] == (edition, pos) and r[3]]
            for number, case, form in corrections.second_forms(edition, title, pos):
                if any((number, case, plain(form)) in r[4] | r[5] for r in mine):
                    continue
                for i, *_, source, _ in mine:
                    if any(s[:2] == (number, case) for s in source):
                        forms[i].add((number, case, form, 'SGJP', False))
                        reverse[form].add(title)
                        break
        # The paradigm link keeps copies of source forms: the mistakes must leave it too.
        now = set().union(*(r[4] for r in records))
        for i, *_ in records:
            row = src.execute('SELECT gaps FROM link WHERE record_id=?', (i,)).fetchone()
            old = json.loads(row[0]) if row else []
            new = [g for g in old if g[2] not in removed_here or (g[0], g[1], plain(g[2])) in now]
            if new != old:
                gaps[i] = json.dumps(new, ensure_ascii=False, separators=(',', ':'))
        # A misspelling may have a page of its own: "genitive plural of ...".
        for wrong in (w for w in removed if plain(w) not in cells):
            for i, senses, blob, start, length in entries(wrong, 'e.id,e.senses,b.payload,e.start,e.length'):
                record = text(blob, start, length)
                if senses or title not in record.get('targets', []):
                    continue
                record['targets'] = [x for x in record['targets'] if x != title]
                record['analyses'] = [a for a in record.get('analyses', []) if a.get('target') != title]
                changed[i] = dump(record)
                if not record['targets'] and not record['analyses']:
                    gone.add(i)
    # What is a misspelling of one word can be a good form of another: point there instead.
    lost = {w for i in gone for w, in src.execute(
        'SELECT t.exact_key FROM title t JOIN entry e ON e.title_id=t.id WHERE e.id=?', (i,))}
    if lost:
        for number, blob in src.execute('SELECT id,payload FROM paradigm'):
            for form in lost & {row[0] for row in json.loads(zlib.decompress(blob))}:
                reverse[form] |= {w for w, in src.execute('''SELECT DISTINCT t.exact_key FROM link l
                    JOIN entry e ON e.id=l.record_id JOIN title t ON t.id=e.title_id
                    WHERE l.paradigm=? AND e.senses>0''', (number,))}
    return changed, gone, gaps


def write_chunks(out, table, items, links=None):
    """Consecutive records, 64 KiB of text at a time. Record n is the nth item, from 1.

    `links` maps the numbers of some articles to paradigm, extra, flags and gaps."""
    group, size, first = [], 0, 1

    def flush():
        row = [first, zlib.compress(b''.join(varint(len(x)) for x in group), 9), zlib.compress(b''.join(group), 9)]
        if links is not None:
            link = b''.join(varint(i) + links[first + i] for i in range(len(group)) if first + i in links)
            row.insert(2, zlib.compress(link, 9) if link else None)
        out.execute(f"INSERT INTO {table} VALUES({','.join('?' * len(row))})", row)
    n = 0
    for n, item in enumerate(items, 1):
        if group and size + len(item) > CHUNK:
            flush()
            group, size, first = [], 0, n
        group.append(item)
        size += len(item)
    if group:
        flush()
    return n


def build(src, target, forms, reverse, single, corrections=None):
    meta = dict(src.execute('SELECT key,value FROM meta'))
    if meta.get('schema') != SOURCE or meta.get('payload_encoding') != 'zlib' or meta.get('token_version') != '0':
        raise ValueError('Expected a published ' + SOURCE + ' pack with zlib blocks')
    stats = Counter()
    changed, gone, fixed_gaps = correct(src, corrections, forms, reverse) if corrections else ({}, set(), {})
    stats['corrected_entries'], stats['removed_misspellings'] = len(changed) - len(gone), len(gone)
    kinds = [p for p, in src.execute('SELECT pos FROM entry GROUP BY pos ORDER BY count(*) DESC,pos')]
    code = {p: i for i, p in enumerate(kinds)}
    with closing(sqlite3.connect(target)) as out:
        out.executescript('''
            PRAGMA page_size=4096;
            PRAGMA journal_mode=OFF;
            CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT NOT NULL) WITHOUT ROWID;
            CREATE TABLE word(plain TEXT NOT NULL,marks TEXT NOT NULL,exact TEXT NOT NULL,entries BLOB NOT NULL,
                PRIMARY KEY(plain,marks,exact)) WITHOUT ROWID;
            CREATE TABLE surface(form TEXT PRIMARY KEY,lemmas TEXT NOT NULL) WITHOUT ROWID;
            CREATE TABLE article(first INTEGER PRIMARY KEY,lengths BLOB NOT NULL,links BLOB,payload BLOB NOT NULL);
            CREATE TABLE paradigm(first INTEGER PRIMARY KEY,lengths BLOB NOT NULL,payload BLOB NOT NULL);
            CREATE TABLE extra(first INTEGER PRIMARY KEY,lengths BLOB NOT NULL,payload BLOB NOT NULL);
        ''')
        for key in ('block_kib', 'token_version', 'payload_encoding'):
            meta.pop(key)
        meta.update(schema=SCHEMA, kinds=json.dumps(kinds, ensure_ascii=False))
        if corrections and 'attribution' in meta:
            meta['attribution'] += (' . LinguaWiki corrected some inflected forms and added accepted variants, following '
                                    'SGJP: see tools/corrections in the LinguaWiki source.')
        out.executemany('INSERT INTO meta VALUES(?,?)', sorted(meta.items()))

        entries = defaultdict(list)
        for i, title, edition, pos in src.execute(
                'SELECT id,title_id,edition,pos FROM entry ORDER BY title_id,edition DESC,ordinal,id'):
            if i in gone:
                entries[title]
                continue
            entries[title].append(varint(i) + varint(code[pos] << 1 | (edition == 'pl')))
        words = []
        for i, exact, key in src.execute('SELECT id,exact_key,search_key FROM title'):
            found = entries.pop(i, None)
            if found == []:
                continue
            words.append((key.translate(FOLD), marks(key), '' if exact == key else exact, b''.join(found or [])))
        if entries:
            raise ValueError('Entries without a title')
        words.sort(key=lambda w: tuple(x.encode() for x in w[:3]))
        out.executemany('INSERT INTO word VALUES(?,?,?,?)', words)
        stats['words'] = len(words)
        del words, entries
        print('Words written', flush=True)

        ids = [i for i, in src.execute('SELECT id FROM paradigm ORDER BY id')]
        number = {i: n for n, i in enumerate(ids, 1)}
        stats['paradigms'] = write_chunks(out, 'paradigm', (
            zlib.decompress(p) for p, in src.execute('SELECT payload FROM paradigm ORDER BY id')))
        extra = {i: n for n, i in enumerate(sorted(forms), 1)}
        stats['supplemented'] = write_chunks(out, 'extra', (json.dumps(
            [[form, NUMBERS.index(n) * 7 + CASES.index(c), usage, int(inferred)]
             for n, c, form, usage, inferred in sorted(forms[i], key=lambda r: tuple(str(x).encode() for x in r))],
            ensure_ascii=False, separators=(',', ':')).encode() for i in sorted(forms)))
        out.executemany('INSERT INTO surface VALUES(?,?)', (
            (w, '\n'.join(shorten(w, x) for x in sorted(reverse[w]))) for w in sorted(reverse)))

        links = {i: (number[p], fixed_gaps.get(i, gaps)) for i, p, gaps in src.execute('SELECT record_id,paradigm,gaps FROM link')}
        pending = set(extra) | single | set(links)

        def article(job):
            first, sizes, link, payload = job
            return (first, zlib.compress(b''.join(map(varint, sizes)), 9), link,
                    zlib.compress(zlib.decompress(payload), 9))

        def articles():
            expected = 1
            rows = src.execute('SELECT id,block_id,start,length FROM entry ORDER BY id')
            for block, group in groupby(rows, key=lambda r: r[1]):
                group, start, link = list(group), 0, b''
                for n, (i, _, at, length) in enumerate(group):
                    if i != expected or at != start:
                        raise ValueError(f'Record {i} is not contiguous')
                    expected, start = expected + 1, start + length
                    if i in pending:
                        pending.discard(i)
                        p, gaps = links.get(i, (0, '[]'))
                        gaps = b'' if gaps == '[]' else gaps.encode()
                        link += (varint(n) + varint(p) + varint(extra.get(i, 0)) +
                                 varint(NO_PLURAL if i in single else 0) + varint(len(gaps)) + gaps)
                payload, = src.execute('SELECT payload FROM block WHERE id=?', (block,)).fetchone()
                sizes = [r[3] for r in group]
                if any(r[0] in changed for r in group):
                    data = zlib.decompress(payload)
                    parts = [changed.get(i) or data[at:at + length] for i, _, at, length in group]
                    sizes, payload = [len(x) for x in parts], zlib.compress(b''.join(parts), 1)
                yield group[0][0], sizes, zlib.compress(link, 9) if link else None, payload
            stats['entries'] = expected - 1

        jobs = articles()
        with ThreadPoolExecutor(os.cpu_count()) as pool:
            while batch := list(islice(jobs, 256)):
                out.executemany('INSERT INTO article VALUES(?,?,?,?)', pool.map(article, batch))
        if pending:
            raise ValueError(f'{len(pending)} supplement records are not in this pack')
        out.commit()
        out.execute('VACUUM')
        if out.execute('PRAGMA integrity_check').fetchone() != ('ok',):
            raise ValueError('Integrity check failed')
    stats['no_plural'] = len(single)
    stats['asterisk_records'] = sum(any(r[4] for r in rows) for rows in forms.values())
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--pack', type=Path, required=True, help='uncompressed published .sqlite pack')
    parser.add_argument('--supplement', type=Path, required=True, help='supplement.csv')
    parser.add_argument('--engine', type=Path, help='output folder of 3-inflect/propose_forms.py')
    parser.add_argument('--plural', type=Path, help='plural.csv')
    parser.add_argument('--no-corrections', action='store_true', help='keep the known mistakes of the source')
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    if args.out.exists():
        sys.exit(f'{args.out} already exists')
    temporary = args.out.with_name(args.out.name + '.tmp')
    temporary.unlink(missing_ok=True)
    corrections = None if args.no_corrections else Corrections()
    try:
        with closing(sqlite3.connect(args.pack.resolve().as_uri() + '?mode=ro', uri=True)) as src:
            stats = build(src, temporary, *load_supplement(args.supplement, args.engine, args.plural),
                          corrections)
        temporary.rename(args.out)
    finally:
        temporary.unlink(missing_ok=True)
    if corrections:
        corrections.write_report(args.out.with_suffix('.corrections.csv'))
        stats.update({f'rules_{k.replace(" ", "_")}': n for k, n in corrections.summary().items()})
    print(json.dumps(dict(stats, bytes=args.out.stat().st_size), indent=2))


if __name__ == '__main__':
    main()
