"""Conservative Polish nominal morphology companion to polish_morphology.

Nouns, adjectives, pronouns, determiners and numerals use case/number cells.
Evidence is indexed by exact lemma, surface AND part of speech. Syncretic
case, gender and animacy labels represent alternatives, not contradictions.
"""
from collections import Counter
import json
import re
import unicodedata

from build_dictionary_pack import real_senses

CASES = ("nominative", "genitive", "dative", "accusative", "instrumental", "locative", "vocative")
NUMBERS = ("singular", "plural")
GENDERS = ("masculine", "feminine", "neuter", "virile", "nonvirile")
ANIMACY = ("animate", "inanimate", "personal", "nonpersonal")
DEGREES = ("positive", "comparative", "superlative")
POSITIONS = {"noun", "name", "proper-noun", "adj", "pron", "det", "num"}
GROUPS = tuple(map(frozenset, (CASES, NUMBERS, GENDERS, ANIMACY, DEGREES)))
GRAMMAR = frozenset().union(*GROUPS)
CASE_ABBR = dict(zip(("m", "d", "c", "b", "n", "msc", "w"), CASES))


def exact(value):
    # Preserve case and diacritics.
    return unicodedata.normalize("NFC", " ".join(str(value or "").split()))


def tags(values):
    result = frozenset(values or ()) & GRAMMAR
    if "plural" in result and "singular" not in result and "masculine" in result:
        # Polish Wiktionary uses masculine for masculine-personal plural.
        result = (result - {"masculine"}) | {"virile"}
    return result


def parts(form):
    # A cell containing prose variants is kept intact. Never split on spaces,
    # "lub", newlines or comma: these may carry qualifiers, not independent forms.
    return [exact(s) for s in exact(form).split(" / ") if exact(s) not in {"", "-", "–", "—"}]


def compatible(left, right):
    # A listed set of cases/genders can represent syncretism. Only allow
    # a candidate to enrich an existing analysis if it matches EVERY explicit
    # dimension it also specifies, not merely a single intersecting value.
    return all(not (left & g and right & g) or left & g <= right & g or right & g <= left & g
               for g in GROUPS)


def enrich_tags(left, right):
    # Do not widen already recorded alternatives based on a different edition.
    return left | frozenset().union(*(right & g for g in GROUPS if not left & g))


def missing(pos, shape):
    result = []
    if not shape & set(CASES):
        result.append("case")
    if not shape & set(NUMBERS) and pos not in {"num", "pron", "det"}:
        result.append("number")
    if pos == "adj" and not shape & set(GENDERS):
        result.append("gender")
    return result


def eligible(form):
    original = set(form.get("tags") or [])
    if original & {"table-tags", "inflection-template", "comparative", "superlative",
                   "adverb", "diminutive", "augmentative", "alternative-of", "romanization"}:
        # Comparative/superlative inflections are valid when actually case-tagged.
        return bool(original & set(CASES)) and not original & {"table-tags", "inflection-template", "romanization"}
    return bool(parts(form.get("form")))


class NominalIndex:
    def __init__(self, db, stage3=False):
        self.db = db
        self.stats = Counter()
        self.by_pos = {}
        self.stage3 = stage3
        self.coverage = Counter()
        self.coverage_by_pos = {}
        db.executescript("""
            CREATE TABLE n_lemmas(pos TEXT,lemma TEXT,count INTEGER, PRIMARY KEY(pos,lemma)) WITHOUT ROWID;
            CREATE TABLE n_wanted(pos TEXT,lemma TEXT,surface TEXT, PRIMARY KEY(pos,lemma,surface)) WITHOUT ROWID;
            CREATE TABLE n_reference(pos TEXT,lemma TEXT,slot TEXT, PRIMARY KEY(pos,lemma,slot)) WITHOUT ROWID;
            CREATE TABLE n_reference_count(pos TEXT,lemma TEXT,count INTEGER, PRIMARY KEY(pos,lemma)) WITHOUT ROWID;
            CREATE TABLE n_evidence(pos TEXT,lemma TEXT,surface TEXT,tags TEXT,origin TEXT,
              PRIMARY KEY(pos,lemma,surface,tags,origin)) WITHOUT ROWID;
        """)

    def primary(self, record):
        pos = record.get("pos")
        if pos not in POSITIONS:
            return
        lemma = exact(record.get("word"))
        pairs = []
        if real_senses(record):
            self.db.execute("INSERT INTO n_lemmas VALUES(?,?,1) ON CONFLICT(pos,lemma) DO UPDATE SET count=count+1",
                            (pos, lemma))
            # Include the lemma itself: original extractor often suppresses
            # nominative singular and other cells identical to the headword.
            pairs.append((pos, lemma, lemma))
            for form in record.get("forms") or []:
                if eligible(form):
                    pairs.extend((pos, lemma, surface) for surface in parts(form.get("form")))
        for sense in record.get("senses") or []:
            targets = sense.get("form_of") or []
            if len(targets) == 1:
                pairs.append((pos, exact(targets[0].get("word")), lemma))
        self.db.executemany("INSERT OR IGNORE INTO n_wanted VALUES(?,?,?)", (p for p in pairs if all(p)))

    @staticmethod
    def slots(pos, forms):
        result = set()
        for form in forms:
            if not eligible(form):
                continue
            shape = tags(form.get("tags"))
            numbers = shape & set(NUMBERS)
            genders = shape & set(GENDERS) if pos == "adj" else {"-"}
            degree = shape & set(DEGREES) if pos == "adj" else set()
            # Explicit case alternatives only; avoid ambiguous number/gender products.
            if len(numbers) != 1 or len(genders) != 1 or len(degree) > 1:
                continue
            if degree & {"comparative", "superlative"}:
                continue
            for case in shape & set(CASES):
                result.add("|".join((case, next(iter(numbers)), next(iter(genders)))))
        return result

    def measure_coverage(self, pos, lemma, before, after):
        values = self.coverage_by_pos.setdefault(pos, Counter())
        def count(key, amount=1):
            values[key] += amount
            self.coverage[key] += amount
        if not self.unique(pos, lemma):
            count("primary_ambiguous_records")
            return
        reference_count = self.db.execute("SELECT count FROM n_reference_count WHERE pos=? AND lemma=?", (pos,lemma)).fetchone()
        if reference_count != (1,):
            count("no_unique_reference")
            return
        expected = {r[0] for r in self.db.execute("SELECT slot FROM n_reference WHERE pos=? AND lemma=?", (pos,lemma))}
        if not expected:
            count("no_comparable_reference")
            return
        count("comparable_records")
        count("reference_cells", len(expected))
        count("reference_cells_missing_before", len(expected - before))
        count("reference_cells_missing_after", len(expected - after))
        count("records_with_missing_after", bool(expected - after))

    def secondary(self, record):
        pos = record.get("pos")
        if pos not in POSITIONS:
            return
        lemma = exact(record.get("word"))

        def add(target, surface, raw, origin):
            shape = tags(raw)
            if not shape & set(CASES):
                return
            self.db.execute("""INSERT OR IGNORE INTO n_evidence SELECT ?,?,?,?,?
              WHERE EXISTS(SELECT 1 FROM n_wanted WHERE pos=? AND lemma=? AND surface=?)""",
                (pos, target, surface, json.dumps(sorted(shape)), origin, pos, target, surface))

        if real_senses(record):
            if self.stage3 and self.db.execute("SELECT 1 FROM n_lemmas WHERE pos=? AND lemma=?", (pos,lemma)).fetchone():
                slots = self.slots(pos, record.get("forms") or [])
                if slots:
                    self.db.execute("INSERT INTO n_reference_count VALUES(?,?,1) ON CONFLICT(pos,lemma) DO UPDATE SET count=count+1", (pos,lemma))
                    self.db.executemany("INSERT OR IGNORE INTO n_reference VALUES(?,?,?)", ((pos,lemma,slot) for slot in slots))
            for form in record.get("forms") or []:
                if eligible(form):
                    for surface in parts(form.get("form")):
                        add(lemma, surface, form.get("tags"), "en:nominal_table")
        for sense in record.get("senses") or []:
            target = sense.get("form_of") or []
            if len(target) == 1:
                add(exact(target[0].get("word")), lemma, sense.get("tags"), "en:nominal_form_of")

    def unique(self, pos, lemma):
        row = self.db.execute("SELECT count FROM n_lemmas WHERE pos=? AND lemma=?", (pos, lemma)).fetchone()
        return row == (1,)

    def evidence(self, pos, lemma, surface, tables_only=False):
        for encoded, source in self.db.execute(
                "SELECT tags,origin FROM n_evidence WHERE pos=? AND lemma=? AND surface=?",
                (pos, lemma, surface)):
            if not tables_only or source == "en:nominal_table":
                yield frozenset(json.loads(encoded)), source

    def count(self, pos, key, value=1):
        self.stats[key] += value
        self.by_pos.setdefault(pos, Counter())[key] += value

    def apply(self, obj, pos, lemma, surface, location, emit):
        before = tags(obj.get("tags"))
        chosen = before
        sources = []
        missing_before = missing(pos, before)
        if not self.unique(pos, lemma):
            status = "ambiguous_lemma"
        elif not missing_before:
            # Keep complete primary analyses untouched, including valid syncretism.
            status = "complete"
        else:
            all_evidence = list(self.evidence(pos, lemma, surface))
            candidates = {}
            for candidate, source in all_evidence:
                if compatible(before, candidate):
                    combined = enrich_tags(before, candidate)
                    candidates.setdefault(combined, set()).add(source)
            maximal = [c for c in candidates if not any(c < other for other in candidates)]
            if len(maximal) == 1 and maximal[0] > before and all(compatible(before, c) for c, _ in all_evidence):
                chosen = maximal[0]
                sources = sorted(candidates[chosen])
                status = "enriched"
            elif len(maximal) > 1:
                status = "ambiguous_analysis"
            elif any(not compatible(before, c) for c, _ in all_evidence):
                status = "conflict"
            else:
                status = "unresolved"
        self.count(pos, "rows")
        self.count(pos, status)
        self.count(pos, "incomplete_before", bool(missing_before))
        self.count(pos, "incomplete_after", bool(missing(pos, chosen)))
        if status == "enriched":
            obj["tags"] = list(obj.get("tags") or []) + sorted(chosen - before)
        if status != "complete":
            emit({"pos": pos, "lemma": lemma, "surface": surface, "location": location,
                  "status": status, "before": sorted(before), "after": sorted(chosen),
                  "missing_after": missing(pos, chosen), "sources": sources})

    def restore_identity(self, record, pos, lemma, location, emit):
        """Restore attested headword-identical case cells only, not new spellings.

        Require a unique primary lemma with an existing case table; no gender
        inferred from suffixes. Do not fill gaps for defective paradigms based on
        an assumed 7x2 shape. For nouns only, where inflection is less ambiguous.
        """
        forms = record.get("forms") or []
        if pos not in {"noun", "name", "proper-noun", "adj"} or not self.unique(pos, lemma):
            return
        # Do not restore across distinct source sense paradigms.
        indices = {str(f.get("sense_index", "")) for f in forms if tags(f.get("tags")) & set(CASES)}
        if len(indices) != 1:
            return
        # Only explicit secondary table evidence, never an inferred case.
        for shape, source in sorted(set(self.evidence(pos, lemma, lemma, True)), key=lambda x: sorted(x[0])):
            # Adjective degree distinctions must not be projected across forms.
            if missing(pos, shape) or shape & {"comparative", "superlative"}:
                continue
            if len(shape & set(CASES)) != 1 or len(shape & set(NUMBERS)) != 1:
                continue
            group = [f for f in forms if tags(f.get("tags")) & set(CASES) == shape & set(CASES)
                     and tags(f.get("tags")) & set(NUMBERS) == shape & set(NUMBERS)
                     and (pos != "adj" or tags(f.get("tags")) & set(GENDERS) == shape & set(GENDERS))]
            # An existing case may have alternative forms; never replace it.
            if group:
                continue
            # Only restore number and gender dimensions already present in a primary paradigm.
            if not any(shape & set(NUMBERS) <= tags(f.get("tags")) for f in forms):
                continue
            if pos == "adj" and not any(shape & set(GENDERS) <= tags(f.get("tags")) for f in forms):
                continue
            new = {"form": lemma, "tags": sorted(shape)}
            forms.append(new)
            self.count(pos, "identity_cells_restored")
            emit({"pos": pos, "lemma": lemma, "surface": lemma, "location": location,
                  "status": "identity_cell_restored", "before": [], "after": sorted(shape),
                  "missing_after": [], "sources": [source]})
        record["forms"] = forms

    def transform(self, record, index, emit):
        pos = record.get("pos")
        if pos not in POSITIONS:
            return
        self.count(pos, "records")
        lemma = exact(record.get("word"))
        if real_senses(record):
            before_slots = self.slots(pos, record.get("forms") or []) if self.stage3 else set()
            forms = []
            for i, form in enumerate(record.get("forms") or []):
                if not eligible(form) or not parts(form.get("form")):
                    forms.append(form)
                    continue
                copies = []
                for surface in parts(form.get("form")):
                    copy = dict(form, form=surface)
                    self.apply(copy, pos, lemma, surface, f"{index}:forms:{i}", emit)
                    copies.append(copy)
                if any(c.get("tags") != form.get("tags") for c in copies):
                    forms.extend(copies)
                else:
                    forms.append(form)
            if "forms" in record:
                record["forms"] = forms
            self.restore_identity(record, pos, lemma, f"{index}:headword", emit)
            if self.stage3:
                self.measure_coverage(pos, lemma, before_slots, self.slots(pos, record.get("forms") or []))
            table = [f for f in record.get("forms", []) if tags(f.get("tags")) & set(CASES)]
            if not table:
                self.count(pos, "lemmas_without_case_table")
            else:
                self.count(pos, "lemmas_with_case_table")
                # Coverage is observed slots, not an assumption all slots exist.
                for number in NUMBERS:
                    for case in CASES:
                        if any({number,case} <= tags(f.get("tags")) for f in table):
                            self.count(pos, "observed_case_number_cells")
        for i, sense in enumerate(record.get("senses") or []):
            target = sense.get("form_of") or []
            if len(target) == 1:
                self.apply(sense, pos, exact(target[0].get("word")), lemma,
                           f"{index}:senses:{i}", emit)
