"""Polish nouns: SGJP (through Morfeusz 2) plus the rules measured in docs/INFLECTION-ENGINE.md."""
from __future__ import annotations

import re
from collections import defaultdict
from functools import lru_cache

import morfeusz2

from core import Proposal, SuffixModel, agrees, unanimous

CASES = dict(nominative='nom', genitive='gen', dative='dat', accusative='acc',
             instrumental='inst', locative='loc', vocative='voc')
NUMBERS = dict(singular='sg', plural='pl')
SINGULAR = {('sg', c) for c in CASES.values()}
PLURAL = {('pl', c) for c in CASES.values()}
SLOTS = sorted(SINGULAR | PLURAL)
OBLIQUE = ('gen', 'dat', 'inst', 'loc')
GENDERS = dict(masculine='m', feminine='f', neuter='n')
OLD_LABELS = {'arch.', 'daw.', 'przest.', 'rzad.', 'stpol.'}
NOT_STANDARD = {'Middle', 'dialectal', 'regional', 'Łowicz', 'Poznań', 'obsolete', 'archaic', 'Lviv', 'Lithuania'}

# support, purity, shortest ending. Tuned on the development half only.
LIMITS = {'f': (5, .97, 2), 'n': (5, .97, 2), 'm1': (40, .99, 3), 'm2': (10, .99, 3), 'm3': (20, .99, 3)}
PREFIXES = set('''super anty pseudo mikro makro mega mini neo post pre pro kontr kontra arcy wice eks foto auto bio
geo hydro elektro nano poli mono multi neuro psycho radio tele termo ultra współ euro eko agro krypto cyber fito zoo
immuno para meta inter hiper hipo endo egzo retro video wideo moto audio pół ćwierć nad pod przed między kino astro
aero bez rusko turbo etno socjo proto quasi'''.split())
# Read one by one: apposition, foreign inflection or an ambiguous head.
HELD = {'niedźwiedziówka kaja', 'auto safari', 'perpetuum mobile', 'quantum placet', 'piano nobile',
        'kamień cerwony', 'wodniak jądra', 'człek świata', 'odprawa celna'}

_m = morfeusz2.Morfeusz(generate=True, analyse=True, whitespace=morfeusz2.KEEP_WHITESPACES)


def slots_of(labels):
    return [(NUMBERS[n], CASES[c]) for n in labels & NUMBERS.keys() for c in labels & CASES.keys()]


def reference_slots(tag):
    p = tag.split(':')
    if p[0] not in ('subst', 'ger'):
        return []
    return [(n, c) for n in p[1].split('.') for c in p[2].split('.') if (n, c) in SINGULAR | PLURAL]


def _table(rows):
    """Drops forms SGJP marks as incorrect; old forms stay only when nothing else fills the cell."""
    current, old = defaultdict(set), defaultdict(set)
    for word, tag, labels in rows:
        labels = {x for y in labels for x in y.split(',')}
        if 'niepopr.' in labels:
            continue
        for slot in reference_slots(tag):
            (old if labels & OLD_LABELS else current)[slot].add(word)
    for slot, words in old.items():
        current.setdefault(slot, words)
    return dict(current)


@lru_cache(None)
def paradigms(lemma):
    """[(genders, is_noun, plural_only, table)] for one exact headword."""
    if ' ' in lemma:
        return []
    groups = defaultdict(list)
    for word, ident, tag, _, labels in _m.generate(lemma):
        if tag.startswith('subst:') and ident.split(':')[0] == lemma:
            groups[ident, 'subst'].append((word, tag, labels))
    if lemma.endswith(('nie', 'cie')):
        for _, _, (_, ident, tag, _, _) in _m.analyse(lemma):
            if tag.startswith('ger:sg:nom'):
                kind = tag.split(':')[4:]
                for word, other, t, _, labels in _m.generate(ident.split(':')[0]):
                    if other == ident and t.startswith('ger:') and t.split(':')[4:] == kind:
                        groups[ident + str(kind), 'ger'].append((word, t, labels))
    result = []
    for (_, kind), rows in groups.items():
        table = _table(rows)
        if kind == 'ger':
            for n in ('sg', 'pl'):
                if (n, 'nom') in table:
                    table.setdefault((n, 'voc'), table[n, 'nom'])
        result.append(({t.split(':')[3][:2] for _, t, _ in rows}, kind == 'subst',
                       any(':pt' in t for _, t, _ in rows), table))
    return result


@lru_cache(None)
def analyses(word):
    return [(x[2][1], x[2][2]) for x in _m.analyse(word)]


def _nominative_adjective(tag, gender=None):
    p = tag.split(':')
    return (p[0] in ('adj', 'ppas', 'pact') and p[1] == 'sg' and 'nom' in p[2].split('.')
            and (gender is None or gender in p[3].split('.')))


def noun_class(entry):
    """m1 person, m2 animal, m3 thing, f, n; None when the source does not say."""
    genders = {GENDERS[g] for g in GENDERS if g in entry.tags}
    if len(genders) != 1:
        return None
    gender = genders.pop()
    if gender != 'm':
        return gender
    kinds = {k for k, v in (('m3', {'inanimate'}), ('m1', {'person', 'personal'}),
                            ('m2', {'animal-not-person', 'nonpersonal'})) if entry.tags & v}
    return kinds.pop() if len(kinds) == 1 else None


def compatible(entry, genders):
    wanted = {GENDERS[g] for g in GENDERS if g in entry.tags}
    if wanted and not any(g[0] in wanted for g in genders):
        return False
    if wanted == {'m'}:
        kinds = set()
        if 'inanimate' in entry.tags: kinds.add('m3')
        if entry.tags & {'person', 'personal'}: kinds.add('m1')
        if entry.tags & {'animal-not-person', 'nonpersonal'}: kinds.add('m2')
        if 'animate' in entry.tags: kinds |= {'m1', 'm2'}
        if 'm3' in kinds and len(kinds) > 1: return False
        if kinds and not genders & kinds: return False
    return True


def animacy_known(entry):
    genders = {g for g in GENDERS if g in entry.tags}
    return noun_class(entry) is not None or bool(genders) and genders != {'masculine'}


def verbal_noun(lemma):
    if not re.search('(anie|enie|ięcie|ycie|arcie)$', lemma):
        return None
    s = lemma[:-1]
    genitive = lemma[:-3] + ('ń' if lemma.endswith('nie') else 'ć')
    singular = dict(nom=lemma, gen=s + 'a', dat=s + 'u', acc=lemma, inst=s + 'em', loc=s + 'u', voc=lemma)
    plural = dict(nom=s + 'a', gen=genitive, dat=s + 'om', acc=s + 'a', inst=s + 'ami', loc=s + 'ach', voc=s + 'a')
    return {**{('sg', c): {w} for c, w in singular.items()}, **{('pl', c): {w} for c, w in plural.items()}}


def _unsafe(lemma, cls):
    """Endings that failed on the development half."""
    if re.search('(dziestka|dziesiątka|setka|dwójka|trójka)[a-ząćęłńóśźż]{4,}$|[aeou]uka$', lemma):
        return True
    if any(_nominative_adjective(t) for _, t in analyses(lemma)):
        return True
    if cls == 'f':
        if lemma.endswith('ia') and lemma[-3:-2] not in 'gkhltrd' and not lemma.endswith(
                ('mania', 'fobia', 'grafia', 'sofia', 'nomia', 'tomia', 'skopia', 'emia', 'terapia', 'geria')):
            return True
        return bool(re.search('sca$|[ao]ca$', lemma)) and not lemma.endswith(('nica', 'wica'))
    if cls == 'm1':
        return bool(re.search('(ak|ek|uch|as|us|yk|iak|ych|och|oł|al)$', lemma)) and not lemma.endswith(
            ('nik', 'olak', 'czyk'))
    return False


@lru_cache(None)
def _adjective(lemma, kind, rest):
    table = defaultdict(set)
    for word, ident, tag, _, labels in _m.generate(lemma.split(':')[0]):
        p = tag.split(':')
        if ident != lemma or 'niepopr' in ','.join(labels) or p[0] != kind:
            continue
        if (kind == 'adj' and p[-1] != 'pos') or (kind != 'adj' and tuple(p[4:]) != rest):
            continue
        for n in p[1].split('.'):
            for c in p[2].split('.'):
                for g in p[3].split('.'):
                    table[n, c, g].add(word)
    return table


def _regular_adjective(word, cls):
    """Adjectives missing from SGJP, only with endings that never vary."""
    g = cls[0]
    if cls == 'm1':
        return None
    stem = soft = None
    for suffix in ('ow', 'sk', 'ck', 'n'):
        velar = suffix in ('sk', 'ck')
        ending = {'m': 'i' if velar else 'y', 'f': 'a', 'n': 'ie' if velar else 'e'}[g]
        if word.endswith(suffix + ending) and len(word) > len(suffix) + 4:
            stem, soft = word[:-len(ending)], velar
    if not stem:
        return None
    i, e = ('i', 'ie') if soft else ('y', 'e')
    masculine = dict(nom=i, gen=e + 'go', dat=e + 'mu', acc=i if cls == 'm3' else e + 'go', inst=i + 'm', loc=i + 'm')
    singular = {'m': masculine, 'f': dict(nom='a', gen=e + 'j', dat=e + 'j', acc='ą', inst='ą', loc=e + 'j'),
                'n': {**masculine, 'nom': e, 'acc': e}}[g]
    plural = dict(nom=e, gen=i + 'ch', dat=i + 'm', acc=e, inst=i + 'mi', loc=i + 'ch')
    return {(n, c, cls): {stem + x} for n, part in (('sg', singular), ('pl', plural)) for c, x in part.items()}


def expression(entry):
    """Head noun and agreeing adjectives inflect; a genitive or prepositional tail does not."""
    tokens = entry.lemma.split(' ')
    if (entry.lemma in HELD or not 2 <= len(tokens) <= 5 or not all(t.isalpha() for t in tokens)
            or tokens[0][0].isupper() or set(tokens) & {'i', 'a', 'oraz', 'albo', 'lub', 'czy', 'ani'}):
        return None
    options = []
    for i, head in enumerate(tokens):
        for genders, _, plural_only, noun in paradigms(head):
            if len(genders) != 1 or plural_only or any(s not in noun for s in SLOTS) or not compatible(entry, genders):
                continue
            g = next(iter(genders))
            agreeing, valid, doubtful = {}, True, False
            for j, word in enumerate(tokens):
                if j == i:
                    continue
                seen = analyses(word)
                tags = [t.split(':') for _, t in seen]
                fits = {(l, p[0], tuple(p[4:]) if p[0] != 'adj' else ()) for (l, t), p in zip(seen, tags)
                        if _nominative_adjective(t, g) and (p[0] != 'adj' or p[-1] == 'pos') and p[-1] != 'neg'}
                near = j < i or all(q in agreeing for q in range(i + 1, j))
                genitive = any(p[0] == 'subst' and 'gen' in p[2].split('.') for p in tags)
                unknown = any(p[0] == 'ign' for p in tags)
                forms = None
                if near and fits:
                    forms = defaultdict(set)
                    stem = word[:-2] if len(word) > 4 else word[:1]
                    for fit in fits:
                        for slot, words in _adjective(*fit).items():
                            chosen = {w for w in words if w.startswith(stem)} or words
                            forms[slot] |= {word} if slot[0] == 'sg' and word in chosen else chosen
                    doubtful |= j > i and genitive
                elif near and tags and tags[0][0] == 'ign' and word.islower():
                    forms = _regular_adjective(word, g)
                    valid &= forms is not None
                elif j < i or any(_nominative_adjective(t, g) for _, t in seen):
                    valid = False
                elif j == i + 1 and any(p[0] == 'subst' and p[1] == 'sg' and 'nom' in p[2].split('.') for p in tags):
                    valid = False
                if forms:
                    valid &= word.islower()
                    agreeing[j] = forms
                elif j > i and unknown:
                    valid = False
            if not valid or doubtful:
                if agreeing:
                    options.append((len(agreeing), None))
                continue
            table = {}
            for n, c in SLOTS:
                words = {''}
                for j, word in enumerate(tokens):
                    part = noun[n, c] if j == i else (
                        agreeing[j].get((n, 'nom' if c == 'voc' else c, g), set()) if j in agreeing else {word})
                    words = {f'{a} {b}'.strip() for a in words for b in part}
                if words:
                    table[n, c] = words
            options.append((len(agreeing), table if len(table) == len(SLOTS) else None))
    if not options:
        return None
    best = max(n for n, _ in options)
    best = [t for n, t in options if n == best]
    return None if None in best else unanimous(best)


def adjectival_noun(entry, cls):
    """Masculine nouns in -y/-i whose adjective is in SGJP (names of languages, for example)."""
    lemma = entry.lemma
    if cls[0] != 'm' or not lemma.endswith(('y', 'i')):
        return None
    tables = []
    for ident, tag in analyses(lemma):
        p = tag.split(':')
        if _nominative_adjective(tag, cls) and (p[0] != 'adj' or p[-1] == 'pos') and p[-1] != 'neg':
            forms = _adjective(ident, p[0], tuple(p[4:]) if p[0] != 'adj' else ())
            tables.append({(n, c): forms.get((n, 'nom' if c == 'voc' else c, cls), set()) for n, c in SLOTS})
    return unanimous(tables) if all(all(t.values()) for t in tables) else None


def plural_note(entry, cells):
    """'none in source' only when English Wiktionary prints a singular table alone.

    Polish Wiktionary often leaves the plural out by accident, so its entries need the
    {{blm}} mark, which this pack does not carry.
    """
    if any(s in PLURAL for s in entry.known.keys() | cells.keys()) or not entry.known:
        return ''
    if any(slot in PLURAL for p in paradigms(entry.lemma) for slot in p[3]):
        return 'unknown'  # SGJP has one, but it did not fit this entry with certainty
    printed = entry.source.keys() & SINGULAR
    return 'none in source' if entry.edition == 'en' and len(printed) >= 6 else 'unknown'


class PolishNouns:
    slots_of = staticmethod(slots_of)
    reference_slots = staticmethod(reference_slots)
    complete = 12

    def __init__(self, entries, extra_words=()):
        self.model = SuffixModel(SLOTS)
        self.editions = defaultdict(list)
        for entry in entries:
            self.editions[entry.lemma].append(entry)
        for word in sorted({e.lemma for e in entries} | set(extra_words)):
            if word.isalpha() and word.islower() and len(word) > 2:
                for genders, is_noun, plural_only, table in paradigms(word):
                    if is_noun and not plural_only and len(genders) == 1:
                        self.model.add(word, next(iter(genders)), table)

    def direct(self, entry, evidence=None):
        """One SGJP paradigm that fits the gender and every known form."""
        fits = [p for p in paradigms(entry.lemma) if compatible(entry, p[0])]
        fits = [p for p in fits if p[1]] or fits
        if evidence:
            fits = [p for p in fits if agrees(p[3], evidence)]
        table = unanimous([p[3] for p in fits])
        return Proposal(table, 'SGJP', False) if table else None

    def class_of(self, entry):
        """Falls back on the other edition when it has exactly one entry for the headword."""
        cls = noun_class(entry)
        same = self.editions[entry.lemma]
        if cls or len(same) != 2:
            return cls
        other = next(e for e in same if e is not entry)
        cls, wanted = noun_class(other), {GENDERS[g] for g in GENDERS if g in entry.tags}
        return cls if other.edition != entry.edition and cls and wanted <= {cls[0]} else None

    def analogy(self, entry, cls=None):
        """Words outside SGJP."""
        lemma, cls = entry.lemma, cls or noun_class(entry)
        if not cls or not lemma.isalpha() or not lemma.islower():
            return None
        table = adjectival_noun(entry, cls)
        if table:
            return Proposal(table, 'adjectival declension', True)
        if _unsafe(lemma, cls):
            return None
        table = verbal_noun(lemma) if cls == 'n' else None
        if table:
            return Proposal(table, 'verbal noun rule', True)
        if cls != 'm1':
            for i in range(1, len(lemma) - 3):
                base = self.model.words.get((lemma[i:], cls))
                if base and lemma[:i] in PREFIXES:
                    return Proposal({s: {lemma[:i] + w for w in ws} for s, ws in base.items()}, 'prefix + SGJP', True)
        table = self.model.guess(lemma, cls, *LIMITS[cls])
        if table and all(re.fullmatch('[a-ząćęłńóśźżéüöäáíúčšžńv.x-]+', w) for ws in table.values() for w in ws):
            return Proposal(table, 'ending analogy', True)
        return None

    def compose(self, entry):
        table = expression(entry) if animacy_known(entry) else None
        return Proposal(table, 'expression', True) if table else None

    def blind(self, entry):
        """Prediction that never looks at the forms printed by the source."""
        if entry.tags & (NOT_STANDARD | {'plural', 'indeclinable'}):
            return None
        if ' ' in entry.lemma:
            return self.compose(entry)
        return self.direct(entry) if paradigms(entry.lemma) else self.analogy(entry)

    def propose(self, entry):
        """(new cells, status, method, generated) for an incomplete entry."""
        lemma, tags = entry.lemma, entry.tags
        known = {s: v for s, v in entry.known.items() if s in SINGULAR | PLURAL}
        no_plural = bool(known) and not known.keys() & PLURAL
        standard = not tags & NOT_STANDARD
        found = None
        if 'indeclinable' in tags:
            found = Proposal({s: {lemma} for s in SLOTS}, 'indeclinable', False)
        else:
            direct = self.direct(entry, known)
            if direct and all(s in direct.table for s in SLOTS) and animacy_known(entry) and 'Middle' not in tags:
                found = direct
            elif standard and 'plural' not in tags:
                found = self.compose(entry) if ' ' in lemma else self.analogy(entry, self.class_of(entry))
        if found and not agrees(found.table, known):
            return {}, 'conflict', found.method, found.generated
        if found:
            keep_plural = not no_plural or found.method in ('SGJP', 'indeclinable')
            cells = {s: v for s, v in found.table.items() if s not in known and (keep_plural or s in SINGULAR)}
            method, generated = found.method, found.generated
        else:
            cells = self._same_cases(entry, known, no_plural) if standard else {}
            method, generated = ('equal cases' if cells else ''), bool(cells)
        have = known.keys() | cells.keys()
        if all(s in have for s in SLOTS):
            status = 'complete'
        elif no_plural and SINGULAR <= have:
            status = 'singular only'
        elif 'plural' in tags and PLURAL <= have and not known.keys() & SINGULAR:
            status = 'plural only'
        else:
            status = 'incomplete'
        return cells, status, method, generated

    def _same_cases(self, entry, known, no_plural):
        lemma, tags, cells = entry.lemma, entry.tags, {}
        if 'plural' in tags and not known.keys() & SINGULAR and all(('pl', c) in known for c in OBLIQUE):
            cells = {('pl', 'nom'): {lemma}, ('pl', 'voc'): {lemma}}
            if 'nonvirile' in tags:
                cells['pl', 'acc'] = {lemma}
        elif no_plural and all(('sg', c) in known for c in OBLIQUE):
            cells = {('sg', 'nom'): {lemma}}
            cls = self.class_of(entry)
            if cls == 'n':
                cells['sg', 'acc'] = cells['sg', 'voc'] = {lemma}
            elif cls == 'm3':
                cells['sg', 'acc'] = {lemma}
            elif cls in ('m1', 'm2'):
                cells['sg', 'acc'] = known['sg', 'gen']
        return {s: v for s, v in cells.items() if s not in known} if agrees(cells, known) else {}
