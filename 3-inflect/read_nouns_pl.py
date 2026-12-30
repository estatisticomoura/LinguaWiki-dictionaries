"""Reads noun entries from a published LinguaWiki hybrid pack."""
from __future__ import annotations

import csv
import json
import re
import sqlite3
import zlib
from functools import lru_cache

from core import Entry


def variants(form):
    """A printed cell may hold several forms and a usage label."""
    form = form.replace('\u00ad', '')
    for part in re.split(r'\s+lub\s+|[\n,;()/]', form):
        part = re.sub(r'^(?:przest|daw|rzad|pot|reg|char)\.\s+', '', part.strip())
        part = re.sub(r'\s+(?:mzw|mrz)$', '', part)
        if part:
            yield part


def nouns(path, language):
    db = sqlite3.connect(f'file:{path}?mode=ro', uri=True)

    @lru_cache(32)
    def block(i):
        return zlib.decompress(db.execute('select payload from block where id=?', (i,)).fetchone()[0])

    query = """select e.id, e.edition, t.exact_key, e.block_id, e.start, e.length, p.payload, l.gaps
        from entry e join title t on t.id = e.title_id
        left join link l on l.record_id = e.id left join paradigm p on p.id = l.paradigm
        where e.pos = 'noun' and e.senses > 0 order by e.id"""
    for i, edition, lemma, b, start, length, paradigm, gaps in db.execute(query):
        record = json.loads(block(b)[start:start + length])
        senses = [set(s.get('tags', [])) for s in record.get('senses', []) if s.get('definition')]
        tags = set(record.get('features') or []).union(*senses)
        source = {}
        for form in record.get('forms', []):
            labels = set(form.get('tags', []) + form.get('raw_tags', []))
            if 'canonical' in labels:
                tags |= labels
            if form.get('form') in ('', '-', '?', '–', '—', None):
                continue
            for slot in language.slots_of(labels):
                source.setdefault(slot, set()).update(variants(form['form']))
        known = {s: set(v) for s, v in source.items()}
        if paradigm:
            for word, tag, *_ in json.loads(zlib.decompress(paradigm)):
                for slot in language.reference_slots(tag):
                    known.setdefault(slot, set()).add(word)
        for number, case, word, _ in json.loads(gaps or '[]'):
            for slot in language.slots_of({number, case}):
                known.setdefault(slot, set()).add(word)
        yield Entry(i, lemma, edition, tags, source, known)


def add_supplement(entries, path, language):
    """Adds the forms of an earlier supplement (supplement.csv)."""
    by_id = {e.id: e for e in entries}
    with open(path, encoding='utf8', newline='') as stream:
        for row in csv.DictReader(stream):
            for slot in language.slots_of({row['numero'], row['caso']}):
                by_id[int(row['id'])].known.setdefault(slot, set()).add(row['forma'])
