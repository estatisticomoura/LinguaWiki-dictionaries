"""Language-independent part of the inflection engine.

A language module supplies the slots of a paradigm, a reference dictionary and
the few rules that are specific to it. Everything else (learning patterns,
measuring them, choosing a paradigm, listing suspect source forms) lives here.

A table is a dict: slot -> set of forms. A slot is any hashable value, for
example ('sg', 'gen') for a Polish or Latin noun.
"""
from __future__ import annotations

import hashlib
from collections import Counter, defaultdict
from dataclasses import dataclass, field


@dataclass
class Entry:
    id: int
    lemma: str
    edition: str
    tags: set
    source: dict                                  # forms printed by the source
    known: dict = field(default_factory=dict)     # source + earlier supplements


@dataclass
class Proposal:
    table: dict
    method: str
    generated: bool   # True: built by rule or analogy, so the app marks it


def agrees(table, evidence):
    """No shared slot may contradict the forms already known."""
    return not any(evidence[s].isdisjoint(table[s]) for s in evidence.keys() & table.keys())


def distance(a, b):
    previous = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        current = [i]
        for j, y in enumerate(b, 1):
            current.append(min(current[-1] + 1, previous[j] + 1, previous[j - 1] + (x != y)))
        previous = current
    return previous[-1]


class SuffixModel:
    """Learns 'words of class C ending in -xyz inflect like this'."""

    def __init__(self, slots, longest=9):
        self.slots, self.longest = list(slots), longest
        self.index = defaultdict(Counter)
        self.words = {}

    def add(self, lemma, cls, table):
        if (lemma, cls) in self.words or any(s not in table for s in self.slots):
            return
        self.words[lemma, cls] = table
        for k in range(1, min(self.longest, len(lemma)) + 1):
            stem = lemma[:-k]
            regular = all(w.startswith(stem) for s in self.slots for w in table[s])
            pattern = tuple(frozenset(w[len(stem):] for w in table[s]) for s in self.slots) if regular else None
            self.index[cls, lemma[-k:]][pattern] += 1

    def guess(self, lemma, cls, support, purity, shortest):
        """Longest ending seen `support` times whose words agree at rate `purity`."""
        for k in range(min(self.longest, len(lemma) - 1), shortest - 1, -1):
            patterns = self.index.get((cls, lemma[-k:]))
            if not patterns or sum(patterns.values()) < support:
                continue
            pattern, count = patterns.most_common(1)[0]
            if pattern and count / sum(patterns.values()) >= purity:
                return {s: {lemma[:-k] + e for e in pattern[i]} for i, s in enumerate(self.slots)}
            if k <= 3:
                return None
        return None


def unanimous(tables):
    """The only table left, or None when candidates differ."""
    tables = [t for t in tables if t]
    return tables[0] if tables and all(t == tables[0] for t in tables) else None


def held_out(lemma):
    """Stable half used for the final measurement. Words sharing an ending stay together."""
    return hashlib.sha256(lemma[-6:].encode()).digest()[0] % 2 == 1


def evaluate(entries, predict, minimum):
    """Compare predictions with complete source tables, hiding those tables."""
    n = Counter()
    disagreements = []
    for entry in entries:
        if len(entry.source) < minimum:
            continue
        n['entries'] += 1
        proposal = predict(entry)
        if not proposal:
            continue
        shared = entry.source.keys() & proposal.table.keys()
        wrong = [s for s in shared if entry.source[s].isdisjoint(proposal.table[s])]
        n['predicted'] += 1
        n['cells'] += len(shared)
        n['wrong_cells'] += len(wrong)
        n['tables_with_difference'] += bool(wrong)
        disagreements += [(entry, s) for s in wrong]
    result = dict(n)
    if n['predicted']:
        result['cell_agreement'] = round(1 - n['wrong_cells'] / n['cells'], 5)
        result['table_agreement'] = round(1 - n['tables_with_difference'] / n['predicted'], 5)
        result['reach'] = round(n['predicted'] / n['entries'], 5)
    return result, disagreements


def suspects(entries, predict, minimum=6, most=4):
    """Source forms that contradict an otherwise matching table.

    A table that differs in more than `most` cells is usually a homonym, so it
    is skipped. The result is a review list, never an automatic correction.
    """
    for entry in entries:
        if len(entry.source) < minimum:
            continue
        proposal = predict(entry)
        if not proposal:
            continue
        shared = entry.source.keys() & proposal.table.keys()
        wrong = [s for s in shared if entry.source[s].isdisjoint(proposal.table[s])]
        if len(shared) < minimum or not 0 < len(wrong) <= most:
            continue
        for slot in sorted(wrong):
            for form in sorted(entry.source[slot]):
                expected = min(sorted(proposal.table[slot]), key=lambda w: distance(form, w))
                elsewhere = any(form in forms for forms in proposal.table.values())
                yield entry, slot, form, expected, 'wrong cell' if elsewhere else 'spelling', proposal.method


def homograph_conflicts(tables):
    """Entries sharing one screen table: indexes whose forms differ from another entry's.

    `tables` is a list of {slot: forms}. An empty table conflicts with nothing.
    """
    return {i for i, a in enumerate(tables) for j, b in enumerate(tables)
            if i != j and any(a[s] != b[s] for s in a.keys() & b.keys())}
