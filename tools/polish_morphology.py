#!/usr/bin/env python3
"""Experimental, offline Polish verb enrichment of raw Wiktextract JSONL.

Only primary records are emitted. The English edition supplies grammatical
evidence, never definitions, translations or examples. Audit is mandatory.
"""
from __future__ import annotations

import argparse
import gzip
from collections import Counter
import json
from pathlib import Path
import re
import sqlite3
import tempfile
import unicodedata

from build_dictionary_pack import file_checksum, records, real_senses, open_jsonl
from polish_declension import NominalIndex
from polish_quality import agreement_gender, verb_assessment, tally

GROUPS = (
    frozenset(("first-person", "second-person", "third-person")),
    frozenset(("singular", "plural")),
    frozenset(("masculine", "feminine", "neuter", "virile", "nonvirile")),
    frozenset(("present", "past", "future", "pluperfect")),
    frozenset(("indicative", "conditional", "imperative", "subjunctive")),
    frozenset(("infinitive", "participle", "gerund", "noun-from-verb")),
)
GRAMMAR = frozenset().union(*GROUPS, {"impersonal"})
NONFINITE = GROUPS[-1]
FINITE = GROUPS[3] | GROUPS[4] | {"impersonal"}
SOURCE_PL = "plwiktionary"
SOURCE_EN = "enwiktionary"


def exact(value):
    # Do not case-fold, strip diacritics, or do approximate matching.
    return unicodedata.normalize("NFC", " ".join(str(value or "").split()))


def grammar(tags):
    return frozenset(t for t in tags if t in GRAMMAR)


def single(tags):
    return all(len(tags & group) <= 1 for group in GROUPS)


def compatible(a, b):
    if not single(a) or not single(b):
        return False
    combined = a | b
    if ("singular" in combined and combined & {"virile", "nonvirile"}) or (
            "plural" in combined and combined & {"masculine", "feminine", "neuter"}):
        return False
    if (a & NONFINITE and b & FINITE) or (b & NONFINITE and a & FINITE):
        return False
    if ("impersonal" in a and b & GROUPS[0]) or ("impersonal" in b and a & GROUPS[0]):
        return False
    return all(not (a & group and b & group) or a & group == b & group for group in GROUPS)


def missing(tags):
    if tags & NONFINITE:
        return []
    if not tags & FINITE:
        return ["finite-category"]
    if "impersonal" in tags:
        return [] if tags & (GROUPS[3] | GROUPS[4]) else ["tense-or-mood"]
    result = []
    if not tags & GROUPS[0]:
        result.append("person")
    if not tags & GROUPS[1]:
        result.append("number")
    if (tags & {"past", "pluperfect", "conditional"}
            and not tags & GROUPS[2]):
        result.append("gender")
    return result


def polish_gloss_tags(sense, lemma):
    """Narrow, anchored Polish form-of abbreviation parser.
    Does not guess from suffixes or free prose; requires the explicit lemma.
    """
    match = None
    for gloss in sense.get("glosses", []):
        match = re.fullmatch(
            r"([123])\.?\s*(?:os\.?\s*)?(lp|lm)\.?\s*"
            r"(m|ż|n|mos|nmos)?\.?\s*(przesz\.?|ter\.?|przysz\.?|)?\s*"
            r"(?:czasownika|od:?)\s+" + re.escape(lemma), exact(gloss), flags=re.IGNORECASE)
        if match:
            break
    if not match:
        return frozenset()
    person, number, gender, tense = match.groups()
    result = {{"1": "first-person", "2": "second-person", "3": "third-person"}[person],
                {"lp": "singular", "lm": "plural"}[number.lower()]}
    g = {"m": "masculine", "ż": "feminine", "n": "neuter", "mos": "virile", "nmos": "nonvirile"}
    t = {"przesz": "past", "ter": "present", "przysz": "future"}
    if gender and gender.lower() in g:
        result.add(g[gender.lower()])
    if tense and tense.lower().rstrip(".") in t:
        result.add(t[tense.lower().rstrip(".")])
    return frozenset(result)


def english_gloss_evidence(sense):
    """Accept a constrained parenthetical analysis only with a Polish lemma link."""
    links = sense.get("links") or []
    for lemma, target in (pair for pair in links if isinstance(pair, list) and len(pair) == 2):
        if not isinstance(lemma, str) or target != lemma + "#Polish":
            continue
        for gloss in sense.get("glosses", []):
            match = re.search(r"\(([^()]*) of " + re.escape(lemma) + r"\)$", gloss)
            if not match:
                continue
            words = match.group(1).split()
            if not words or any(word not in GRAMMAR for word in words):
                continue
            linked = {label for label, url in links if isinstance(url, str)
                      and url.startswith("Appendix:Glossary#")}
            tags = grammar(words)
            if tags <= linked and tags & GROUPS[0] and tags & GROUPS[1] and tags & FINITE:
                yield lemma, tags


def surfaces(form):
    return [exact(x) for x in exact(form).split(" / ") if exact(x) not in ("", "-", "–", "—")]


def primary_keys(record):
    if record.get("pos") != "verb":
        return
    lemma = exact(record.get("word"))
    if real_senses(record):
        for form in record.get("forms") or []:
            tags = form.get("tags") or []
            if set(tags) & {"table-tags", "inflection-template"}:
                continue
            for surface in surfaces(form.get("form")):
                yield lemma, surface
    for sense in record.get("senses") or []:
        targets = sense.get("form_of") or []
        if len(targets) == 1:
            yield exact(targets[0].get("word")), lemma


def english_polish_records(path):
    # The English edition has hundreds of headword languages. A cheap literal
    # prefilter avoids decoding many irrelevant JSON records; the top-level
    # language check remains authoritative.
    with open_jsonl(path) as stream:
        for line in stream:
            if '"pl"' not in line:
                continue
            record = json.loads(line)
            if record.get("lang_code") == "pl":
                yield record


def index_sources(db, primary, secondary, nominal, stage3=False):
    db.executescript("""
        CREATE TABLE wanted(lemma TEXT, surface TEXT, PRIMARY KEY(lemma,surface)) WITHOUT ROWID;
        CREATE TABLE lemmas(lemma TEXT PRIMARY KEY, count INTEGER) WITHOUT ROWID;
        CREATE TABLE paradigms(lemma TEXT, signature TEXT, PRIMARY KEY(lemma,signature)) WITHOUT ROWID;
        CREATE TABLE evidence(lemma TEXT,surface TEXT,tags TEXT,origin TEXT,
            PRIMARY KEY(lemma,surface,tags,origin)) WITHOUT ROWID;
    """)
    for record in records(primary, "pl"):
        nominal.primary(record)
        if record.get("pos") == "verb" and real_senses(record):
            db.execute("INSERT INTO lemmas VALUES(?,1) ON CONFLICT(lemma) DO UPDATE SET count=count+1",
                       (exact(record.get("word")),))
            if stage3:
                # Exact full table equivalence; empty tables and differing
                # homographs remain blocked. Definitions are never merged.
                forms = record.get("forms") or []
                signature = json.dumps(sorted(json.dumps(f, sort_keys=True, ensure_ascii=False)
                                              for f in forms), ensure_ascii=False)
                db.execute("INSERT OR IGNORE INTO paradigms VALUES(?,?)",
                           (exact(record.get("word")), signature))
        db.executemany("INSERT OR IGNORE INTO wanted VALUES(?,?)",
                       ((l, s) for l, s in primary_keys(record) if l and s))
    db.commit()

    def add(lemma, surface, tags, origin):
        lemma, surface = exact(lemma), exact(surface)
        tags = grammar(tags)
        if not tags or not single(tags) or not tags & (FINITE | NONFINITE):
            return
        if not compatible(tags, tags):
            return
        db.execute("""INSERT OR IGNORE INTO evidence SELECT ?,?,?,?
            WHERE EXISTS(SELECT 1 FROM wanted WHERE lemma=? AND surface=?)""",
                   (lemma, surface, json.dumps(sorted(tags)), origin, lemma, surface))

    for count, record in enumerate(english_polish_records(secondary), 1):
        nominal.secondary(record)
        if count % 50000 == 0:
            db.commit()
        if record.get("pos") != "verb":
            continue
        lemma = exact(record.get("word"))
        if real_senses(record):
            for form in record.get("forms") or []:
                if set(form.get("tags") or []) & {"table-tags", "inflection-template"}:
                    continue
                for surface in surfaces(form.get("form")):
                    add(lemma, surface, form.get("tags") or [], "en:table")
        for sense in record.get("senses") or []:
            targets = sense.get("form_of") or []
            if len(targets) == 1:
                add(targets[0].get("word"), lemma, sense.get("tags") or [], "en:form_of")
            elif not targets:
                for target, tags in english_gloss_evidence(sense):
                    add(target, lemma, tags, "en:gloss_links")
        if count % 50000 == 0:
            db.commit()
    db.commit()


def reconcile(db, lemma, surface, original, extra=frozenset(), stage3=False):
    before = grammar(original)
    if before & NONFINITE:
        return before, "outside_scope", []
    if not compatible(before, before) or not compatible(before, extra):
        return before, "conflict", []
    local = before | extra
    count = db.execute("SELECT count FROM lemmas WHERE lemma=?", (lemma,)).fetchone()
    if count is None or count[0] != 1:
        signatures = db.execute("SELECT signature FROM paradigms WHERE lemma=?", (lemma,)).fetchall() if stage3 else []
        if len(signatures) != 1 or signatures[0][0] == "[]":
            return before, "ambiguous_lemma", []
    candidates = {}
    incompatible = False
    for encoded, origin in db.execute("SELECT tags,origin FROM evidence WHERE lemma=? AND surface=?",
                                      (lemma, surface)):
        tags = frozenset(json.loads(encoded))
        if not compatible(local, tags):
            incompatible = True
            continue
        combined = local | tags
        candidates.setdefault(combined, set()).add(origin)
    # Discard strictly subsumed analyses, never union independent interpretations.
    maximal = [c for c in candidates if not any(c < other for other in candidates)]
    if len(maximal) > 1:
        return before, "ambiguous_analysis", []
    if not maximal:
        if incompatible:
            return before, "conflict", []
        if local > before:
            return local, "enriched", ["pl:gloss"]
        return before, "complete" if not missing(before) else "unresolved", []
    chosen = maximal[0]
    # A conflicting candidate can represent another valid reading. It cannot
    # overwrite a fully specified local dimension, nor supply missing tags.
    if incompatible and chosen > before:
        return before, "conflict", []
    if chosen == before:
        return before, "complete" if not missing(before) else "unresolved", []
    if not chosen & FINITE or chosen & NONFINITE:
        return before, "outside_scope", []
    origins = candidates[chosen] | ({"pl:gloss"} if extra - before else set())
    return chosen, "enriched", sorted(origins)


def write_json(handle, value):
    handle.write(json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n")


def run(primary, secondary, output, audit, report, stage3=False):
    paths = [p.resolve() for p in (primary, secondary, output, audit, report)]
    if len(set(paths)) != len(paths):
        raise ValueError("Inputs and outputs must be different files")
    if any(p.exists() for p in (output, audit, report)):
        raise FileExistsError("Prototype refuses to overwrite output, audit or report")
    for path in (output, audit, report):
        path.parent.mkdir(parents=True, exist_ok=True)
    stats = Counter()
    quality_before, quality_after = Counter(), Counter()
    with tempfile.TemporaryDirectory(prefix="morphology-") as work:
        with sqlite3.connect(Path(work) / "evidence.sqlite") as db:
            nominal = NominalIndex(db, stage3)
            index_sources(db, primary, secondary, nominal, stage3)
            stats["evidence_rows"] = db.execute("SELECT count(*) FROM evidence").fetchone()[0]
            def apply(obj, lemma, surface, sink, location, extra=frozenset()):
                original = list(obj.get("tags") or [])
                before = grammar(original)
                chosen, status, origins = reconcile(db, lemma, surface, original, extra, stage3)
                if stage3:
                    tally(quality_before, verb_assessment(surface, original))
                    inferred = agreement_gender(surface, chosen)
                    if inferred and not chosen & GROUPS[2] and status not in {"conflict", "ambiguous_analysis"}:
                        # Local agreement rules depend on explicit person/number,
                        # not on cross-lemma matching. Do not override source tags.
                        candidate = chosen | {inferred}
                        if compatible(candidate, candidate):
                            chosen = candidate
                            origins = sorted(set(origins) | {"rule:pl_l_participle_v1"})
                            stats["rule_gender_enriched"] += 1
                            status = "enriched"
                    tally(quality_after, verb_assessment(surface, chosen))
                stats[status] += 1
                if status != "outside_scope":
                    stats["in_scope_rows"] += 1
                    stats["incomplete_before"] += bool(missing(before)) or not compatible(before, before)
                    stats["incomplete_after"] += bool(missing(chosen)) or not compatible(chosen, chosen)
                if status == "enriched":
                    obj["tags"] = original + sorted(chosen - before)
                if status != "outside_scope":
                    item = {"lemma": lemma, "surface": surface, "location": location,
                            "status": status, "before": sorted(before),
                            "after": sorted(chosen), "missing_after": missing(chosen),
                            "sources": origins}
                    if status in {"conflict", "ambiguous_analysis", "ambiguous_lemma"}:
                        item["candidates"] = [
                            {"tags": json.loads(tags), "source": source}
                            for tags, source in db.execute(
                                "SELECT tags,origin FROM evidence WHERE lemma=? AND surface=?",
                                (lemma, surface))
                        ]
                    write_json(sink, item)
            def open_output(path):
                return gzip.open(path, "xt", encoding="utf-8", compresslevel=3) if path.suffix == ".gz" else path.open("x", encoding="utf-8")
            with open_output(output) as out, open_output(audit) as log:
                for index, record in enumerate(records(primary, "pl"), 1):
                    stats["polish_records"] += 1
                    if record.get("pos") == "verb":
                        lemma = exact(record.get("word"))
                        if real_senses(record):
                            forms = []
                            for i, form in enumerate(record.get("forms") or []):
                                tags = set(form.get("tags") or [])
                                if tags & {"table-tags", "inflection-template"} or not surfaces(form.get("form")):
                                    forms.append(form)
                                    continue
                                parts = surfaces(form.get("form"))
                                changed = []
                                for surface in parts:
                                    copy = dict(form, form=surface)
                                    apply(copy, lemma, surface, log, f"{index}:forms:{i}")
                                    changed.append(copy)
                                if any(x.get("tags") != form.get("tags") for x in changed):
                                    forms.extend(changed)
                                else:
                                    forms.append(form)
                            if "forms" in record:
                                record["forms"] = forms
                        for i, sense in enumerate(record.get("senses") or []):
                            targets = sense.get("form_of") or []
                            if len(targets) == 1:
                                target = exact(targets[0].get("word"))
                                apply(sense, target, lemma, log, f"{index}:senses:{i}",
                                      polish_gloss_tags(sense, target))
                    nominal.transform(record, index, lambda item: write_json(log, item))
                    write_json(out, record)
            nominal_stats = dict(nominal.stats)
            nominal_by_pos = {key: dict(value) for key, value in nominal.by_pos.items()}
    result = {"prototype": 2 if stage3 else 1, "scope": "Polish finite verbs and conservative nominal declension; existing primary headwords only",
              "primary": {"edition": SOURCE_PL, "sha256": file_checksum(primary)},
              "secondary": {"edition": SOURCE_EN, "sha256": file_checksum(secondary)},
              "output_sha256": file_checksum(output), "audit_sha256": file_checksum(audit),
              "counts": dict(stats), "nominal_counts": nominal_stats, "nominal_by_pos": nominal_by_pos,
              "release_ready": False}
    if stage3:
        result["quality_v2"] = {"before":dict(quality_before), "after":dict(quality_after),
                                "nominal_reference_coverage":dict(nominal.coverage),
                                "nominal_reference_by_pos":{k:dict(v) for k,v in nominal.coverage_by_pos.items()}}
    report.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--primary", required=True, type=Path, help="Raw Polish-edition JSONL[.gz]")
    parser.add_argument("--secondary", required=True, type=Path, help="Raw English-edition JSONL[.gz]")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--audit", required=True, type=Path)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--stage3", action="store_true", help="Version 2 evaluation and explicit local agreement rules")
    args = parser.parse_args()
    print(json.dumps(run(args.primary, args.secondary, args.output, args.audit, args.report, args.stage3),
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
