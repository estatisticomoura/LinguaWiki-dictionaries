#!/usr/bin/env python3
"""Compares the inflection tables of two editions and lists the forms that are probably wrong.

    python3 1-extract/compare_editions.py cs.jsonl.gz en.jsonl.gz --language cs --out folder

The editions are written by different people and in different ways, so the same mistake rarely
appears in both. When they disagree, a third opinion decides: the inflection learnt from words
whose tables are equal in both. What it cannot decide goes to a separate list. Nothing here is a
correction. A person has to look at each line before reporting it.

Many cells accept two forms, such as the plurals "Novákové" and "Nováci". When several words show
two endings side by side in one cell, a difference between those endings is a variant, not a mistake,
and it has its own list.
"""
import argparse
from collections import Counter, defaultdict
import csv
import gzip
import json
from pathlib import Path
import sys
import unicodedata
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "3-inflect"))
from core import SuffixModel, agrees, distance  # noqa: E402

CASES = ("nominative", "genitive", "dative", "accusative", "vocative", "locative", "instrumental")
NUMBERS = ("singular", "plural")
PERSONS = ("first-person", "second-person", "third-person")
NOUN = [(number, case) for number in NUMBERS for case in CASES]
KINDS = {"noun": "noun", "name": "noun", "adj": "adjective", "verb": "verb"}
LIMITS = (5, .97, 2)     # words with the same ending, how often they agree, shortest ending
MOST = 4                 # more different cells than this usually mean two different words


def slots(kind, tags):
    """Cells that a form belongs to. Empty when its description is not complete."""
    number = [x for x in NUMBERS if x in tags]
    case = [x for x in CASES if x in tags]
    if len(number) != 1 or "dual" in tags or "short-form" in tags:
        return []
    if kind == "noun":
        return [(number[0], case[0])] if len(case) == 1 else []
    if kind == "adjective":
        if len(case) != 1 or tags & {"comparative", "superlative"}:
            return []
        genders = []
        if "masculine" in tags:
            genders += [x for x in ("animate", "inanimate") if x in tags] or ["animate", "inanimate"]
        genders += [x for x in ("feminine", "neuter") if x in tags]
        return [(number[0], case[0], gender) for gender in genders]
    person = [x for x in PERSONS if x in tags]
    if len(person) != 1 or tags & {"participle", "conditional", "past", "passive", "transgressive"}:
        return []
    return [(number[0], person[0], "imperative" if "imperative" in tags else "indicative")]


def table(record, kind):
    result = defaultdict(set)
    for form in record.get("forms", []):
        word = unicodedata.normalize("NFC", form.get("form", "")).strip()
        # Compound tenses such as "budu dělat" follow from the other cells.
        if not word or word in "-–—" or kind == "verb" and " " in word:
            continue
        # Some editors write two forms as "a, b" or mark one with an asterisk that refers to a note.
        words = {part.strip(" *†") for part in word.split(",")} - {""}
        for slot in slots(kind, set(form.get("tags", []))):
            result[slot] |= words
    return dict(result)


def gender(record):
    tags = set(record.get("tags", []))
    senses = [set(sense.get("tags", [])) for sense in record.get("senses", [])]
    if senses:
        tags |= set.intersection(*senses)
    found = [x for x in ("masculine", "feminine", "neuter") if x in tags]
    if len(found) != 1:
        return None
    if found[0] != "masculine":
        return found[0]
    animacy = [x for x in ("animate", "inanimate") if x in tags]
    return "masculine " + animacy[0] if len(animacy) == 1 else None


def read(path):
    """{(word, kind): [(gender, table)]} of the records that have a table."""
    result = defaultdict(list)
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        for line in stream:
            record = json.loads(line)
            kind = KINDS.get(record.get("pos"))
            if kind and (cells := table(record, kind)):
                sex = gender(record) if kind == "noun" else ""
                if (sex, cells) not in result[unicodedata.normalize("NFC", record["word"]), kind]:
                    result[unicodedata.normalize("NFC", record["word"]), kind].append((sex, cells))
    return result


def pair(ones, others):
    """The tables of one word in both editions, or None when homographs leave a doubt."""
    if len(ones) == len(others) == 1:
        (a, x), (b, y) = ones[0], others[0]
        return (a or b, x, y) if not a or not b or a == b else None
    known = [(a, x, y) for a, x in ones for b, y in others if a and a == b]
    return known[0] if len(known) == 1 else None


def different(a, b):
    return sorted(slot for slot in a.keys() & b.keys() if a[slot].isdisjoint(b[slot]))


def endings(a, b):
    """What is left of two forms after the part they share, in alphabetical order."""
    n = 0
    while n < min(len(a), len(b)) and a[n] == b[n]:
        n += 1
    return tuple(sorted((a[n:], b[n:])))


def variation(*editions, least=3):
    """Endings that at least three words show side by side in the same cell."""
    seen = defaultdict(set)
    for edition in editions:
        for (word, kind), tables in edition.items():
            for _, cells in tables:
                for slot, forms in cells.items():
                    for a in forms:
                        for b in forms:
                            if a < b:
                                seen[kind, slot, endings(a, b)].add(word)
    return {key for key, words in seen.items() if len(words) >= least}


def compare(one, two):
    """Rows for each edition, rows without a decision and the counts."""
    counts = Counter()
    pairs, model = [], {}
    for key in sorted(one.keys() & two.keys()):
        if joined := pair(one[key], two[key]):
            pairs.append((key, *joined))
        else:
            counts["homographs left out"] += 1
    shapes = {"noun": NOUN}
    for kind in ("adjective", "verb"):
        seen = Counter(slot for (_, k), _, a, b in pairs if k == kind for slot in a.keys() & b.keys())
        total = max(seen.values(), default=0)
        shapes[kind] = sorted(slot for slot, n in seen.items() if n >= total * .9)
    for (word, kind), sex, a, b in pairs:
        shared = {slot: a[slot] & b[slot] for slot in a.keys() & b.keys()}
        if sex is not None and " " not in word and all(shared.get(slot) for slot in shapes[kind]):
            model.setdefault(kind, SuffixModel(shapes[kind])).add(word, sex, shared)

    def analogy(word, kind, sex):
        if sex is None or " " in word or kind not in model:
            return None
        return model[kind].guess(word, sex, *LIMITS)

    accepted = variation(one, two)

    def variant(kind, slot, a, b):
        return any((kind, slot, endings(x, y)) in accepted for x in a for y in b)

    rows = {"one": [], "two": [], "undecided": [], "other word": [], "variants": []}
    for (word, kind), sex, a, b in pairs:
        counts[f"{kind}: tables in both"] += 1
        wrong = different(a, b)
        if not wrong:
            counts[f"{kind}: equal"] += 1
            continue
        counts[f"{kind}: different"] += 1
        third = analogy(word, kind, sex)
        for slot in wrong:
            row = [word, kind, sex or "", " ".join(slot), " / ".join(sorted(a[slot])), " / ".join(sorted(b[slot]))]
            if variant(kind, slot, a[slot], b[slot]):
                rows["variants"].append(row)
                continue
            if len(wrong) > MOST:
                rows["other word"].append(row)
                continue
            votes = [bool(third and not x[slot].isdisjoint(third.get(slot, set()))) for x in (a, b)]
            target = "one" if votes == [False, True] else "two" if votes == [True, False] else "undecided"
            rows[target].append(row)
    # Tables that only one edition has. Here there are two opinions, not three.
    for name, own, other in (("one alone", one, two), ("two alone", two, one)):
        rows[name] = []
        for (word, kind), tables in sorted(own.items()):
            if (word, kind) in other or len(tables) != 1:
                continue
            sex, cells = tables[0]
            third = analogy(word, kind, sex)
            wrong = different(cells, third) if third else []
            if 0 < len(wrong) <= 2 and len(cells) >= 6:
                for slot in wrong:
                    if variant(kind, slot, cells[slot], third[slot]):
                        continue
                    expected = min(sorted(third[slot]), key=lambda x: distance(sorted(cells[slot])[0], x))
                    rows[name].append([word, kind, sex or "", " ".join(slot), " / ".join(sorted(cells[slot])), expected])
    counts.update({f"list: {name}": len(value) for name, value in rows.items()})
    return rows, dict(sorted(counts.items()))


def write(path, header, rows):
    with path.open("w", newline="", encoding="utf-8") as target:
        output = csv.writer(target)
        output.writerow(header)
        output.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("own", type=Path, help="records of the edition of the language")
    parser.add_argument("english", type=Path, help="records of the English edition")
    parser.add_argument("--language", required=True)
    parser.add_argument("--out", type=Path, required=True)
    options = parser.parse_args()
    options.out.mkdir(parents=True, exist_ok=True)
    rows, counts = compare(read(options.own), read(options.english))
    start = ["word", "class", "gender", "cell"]
    for edition, sure, alone, swap in ((options.language, "one", "one alone", False), ("en", "two", "two alone", True)):
        lines = []
        for certain, source in ((True, rows[sure]), (False, rows[alone])):
            for word, kind, sex, cell, x, y in source:
                here, expected = (y, x) if swap and certain else (x, y)
                lines.append([word, kind, sex, cell, here, expected, "other edition and analogy" if certain else "analogy only",
                              f"https://{edition}.wiktionary.org/wiki/{quote(word.replace(' ', '_'))}"])
        write(options.out / f"probable-errors-{edition}.csv", [*start, "written", "expected", "evidence", "page"], lines)
    titles = [f"{options.language} edition", "en edition"]
    write(options.out / "undecided.csv", start + titles, rows["undecided"])
    write(options.out / "different-tables.csv", start + titles, rows["other word"])
    write(options.out / "variants.csv", start + titles, rows["variants"])
    (options.out / "comparison.json").write_text(json.dumps(counts, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    for name, value in counts.items():
        print(f"  {name}: {value}")


if __name__ == "__main__":
    main()
