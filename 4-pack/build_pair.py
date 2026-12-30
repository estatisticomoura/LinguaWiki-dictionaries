#!/usr/bin/env python3
"""Builds the dictionary of a language from the two editions read by 1-extract/extract_pair.py.

    python3 4-pack/build_pair.py LinguaWiki-cs-extraction.zip --language cs --out dictionary.sqlite

The explanations of the two editions stay apart. Where a table is missing, there are two helps, in
this order, and both are marked: the table of the other edition, and the inflection learnt from the
nouns that are equal in both, only when that is almost certain. See docs/PACK-FORMAT.md.
"""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
import gzip
import io
import json
from pathlib import Path
import re
import sqlite3
import sys
import unicodedata
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "1-extract"), str(ROOT / "3-inflect"), str(ROOT / "4-pack")]
from build_pack import CASES, NUMBERS, SCHEMA, shorten, varint, write_chunks  # noqa: E402
import compare_editions as compare  # noqa: E402
from corrections import Corrections  # noqa: E402
from core import SuffixModel  # noqa: E402
from language import load  # noqa: E402

GRAMMAR = {*CASES, *NUMBERS, "dual", "masculine", "feminine", "neuter", "animate", "inanimate", "first-person", "second-person",
           "third-person", "indicative", "imperative", "present", "past", "future", "active", "passive", "participle",
           "transgressive", "comparative", "superlative", "infinitive", "adjectival", "noun-from-verb", "possessive",
           "short-form", "form-of", "colloquial", "rare", "dated", "archaic", "obsolete", "literary", "poetic", "dialectal", "regional", "error-unrecognized-form"}
FEATURES = ("masculine", "feminine", "neuter", "animate", "inanimate", "perfective", "imperfective", "plural-only",
            "singular-only", "indeclinable", "reflexive", "transitive", "intransitive")
# A sense with none of these does not describe an inflected form. Some pages link a definition as if it did.
PLACES = {*CASES, *NUMBERS, "first-person", "second-person", "third-person", "imperative", "participle", "transgressive",
          "comparative", "superlative", "infinitive"}
EMPTY = {"", "-", "–", "—"}
STRICT = (20, .99, 3)       # like LIMITS in compare_editions.py, for forms that nobody wrote


def clean(text):
    return " ".join(unicodedata.normalize("NFC", str(text or "")).split())


def canonical(word):
    return clean(word).lower()


def split_letters(key, letters, simple):
    """("zena", mark of ž): the spelling without the letters of the language, and where they were."""
    plain, marks, position = [], [], 0
    step = max(2, *map(simple.count, simple))
    for c in key:
        n = letters.find(c)
        plain.append(simple[n] if n >= 0 else c)
        if n >= 0:
            # Several letters may become the same one, as é and ě. The rest of the number tells them apart.
            marks.append(chr(0x30 + step * position + simple[:n].count(simple[n])))
        position += 2 if ord(c) > 0xffff else 1
    return "".join(plain), "".join(marks)


def forms_of(record, usage=()):
    """Forms with their description. Two forms in one cell become two forms.

    `usage` translates the notes of the edition, such as "knižně", to the labels that the app knows."""
    result = []
    for form in record.get("forms", []):
        tags = [x for x in form.get("tags", []) if x != "error-unrecognized-form"]
        if {"table-tags", "inflection-template", "class"} & set(tags):
            continue
        tags = ["colloquial" if x == "colloquially" else x for x in tags]
        raw = []
        for note in form.get("raw_tags", []):
            for part in note.split(", "):
                if part not in usage:
                    raw.append(part)
                elif usage[part] not in tags:
                    tags.append(usage[part])
        # English Wiktionary joins cells of the plural and then names only what differs: "inanimate", "feminine".
        # The singular is always named.
        sex = {"masculine", "feminine", "neuter", "animate", "inanimate"} & set(tags)
        if record.get("pos") in ("adj", "det", "pron", "num") and sex and not {*NUMBERS, "dual"} & set(tags) and \
                {*CASES, "short-form"} & set(tags):
            tags.append("plural")
            if "inanimate" in sex and "masculine" not in sex:
                tags.append("masculine")
        if tags == ["positive"] and clean(form.get("form")) == clean(record["word"]):
            continue
        parts = clean(form.get("form")).split(", ") if tags else [clean(form.get("form"))]
        for word in parts:
            word = word.strip(" *†")
            row = {"form": word, "tags": tags}
            if raw:
                row["raw_tags"] = raw
            if word not in EMPTY and row not in result:
                result.append(row)
    # The English tables join the accusative plural of three genders in one cell, which is read as feminine only.
    cells = [set(x["tags"]) for x in result]
    if any({"plural", "nominative", "masculine"} <= x for x in cells) and \
            not any({"plural", "accusative", "masculine"} <= x for x in cells):
        for row in result:
            if {"plural", "accusative", "feminine"} <= set(row["tags"]):
                row["tags"] = [*row["tags"], "masculine"]
    return result


def in_table(form):
    """Whether a form is a cell of a table, and not a related word such as a diminutive."""
    tags = set(form["tags"])
    return bool(tags) and tags <= GRAMMAR and bool(tags & {*CASES, "first-person", "second-person", "third-person", "participle",
                                                           "transgressive", "infinitive", "noun-from-verb"})


def linked(sense, pattern):
    """The words this sense is a form of. Pages that name the word without a template are read by the pattern."""
    links = sense.get("form_of")
    if links:
        return [] if any(link.get("extra") for link in links) else [clean(x["word"]) for x in links if clean(x.get("word"))]
    found = pattern.match(clean(" ".join(sense.get("glosses", []))))
    return found["word"].split(", ") if found else []


def analysis(sense, words, grammar):
    """What a sense such as "genitive plural of žena" says of the form. Empty for a real definition."""
    if not words or {"possessive", "diminutive", "relational", "augmentative"} & set(sense.get("tags", [])):
        return []
    tags = [x for x in sense.get("tags", []) if x in GRAMMAR and x != "form-of"]
    if not PLACES & set(tags):
        text = clean(" ".join(sense.get("glosses", [])))
        for word in words:
            text = text.rpartition(word)[0] or text
        for word in re.split(r"[ /]", text.lower()):
            if word in PLACES | GRAMMAR and word not in tags:
                tags.append(word)
            for start, tag in grammar.items():
                if word.startswith(start) and tag not in tags:
                    tags.append(tag)
    return tags if PLACES & set(tags) else []


class Article:
    """One record of one edition, ready for the pack."""

    def __init__(self, record, edition, settings):
        self.word = clean(record["word"])
        self.edition, self.pos = edition, record.get("pos", "unknown")
        self.forms = forms_of(record, settings["usage"])
        if corrections := settings.get("corrections"):
            corrected = {"forms": self.forms}
            corrections.apply(edition, self.word, self.pos, corrected)
            self.forms = corrected["forms"]
        self.table = any(in_table(x) for x in self.forms)
        self.gender = compare.gender(record) if self.pos in ("noun", "name") else None
        self.senses, self.analyses, self.expressions = [], [], []
        for number, sense in enumerate(record.get("senses", []), 1):
            definition = clean("; ".join(clean(x) for x in sense.get("glosses", []) if clean(x)))
            if not definition or "no-gloss" in sense.get("tags", []):
                continue
            words = linked(sense, settings["patterns"][edition])
            if self.pos == "phrase" and words == [definition] != [self.word]:
                # A list of expressions that contain the word, each with its own page.
                self.expressions.append(definition)
                continue
            if tags := analysis(sense, words, settings["grammar"]):
                self.analyses += [{"target": word, "tags": tags, "text": definition} for word in words]
                if not self.table:
                    continue
            item = {"definition": definition, "sense_index": str(number)}
            examples = []
            for example in sense.get("examples", []):
                if (text := clean(example.get("text"))) and all(x["text"] != text for x in examples):
                    examples.append({"text": text} | ({"translation": clean(example["translation"])} if example.get("translation") else {}))
            if examples:
                item["examples"] = examples
            if tags := [x for x in sense.get("tags", []) if x != "form-of"]:
                item["tags"] = tags
            self.senses.append(item)
        self.rest = {}
        sounds = []
        for sound in record.get("sounds", []):
            row = [clean(sound.get("ipa")), sound.get("tags", []) + sound.get("raw_tags", [])]
            if row[0] and row not in sounds:
                sounds.append(row)
        if sounds:
            self.rest["pronunciations"] = sounds
        if features := [x for x in FEATURES if x in record.get("tags", [])]:
            self.rest["features"] = features
        etymology = record.get("etymology_texts") or [record.get("etymology_text", "")]
        etymology = "\n\n".join(clean(x) for x in etymology if clean(x) and not clean(x).startswith("See the etymology"))
        if etymology:
            self.rest["etymology"] = etymology
        translations = []
        for item in record.get("translations", []):
            row = {"word": clean(item.get("word")), "lang": clean(item.get("lang")), "code": item.get("lang_code", "")}
            if item.get("sense_index"):
                row["sense_index"] = str(item["sense_index"])
            if item.get("sense"):
                row["sense"] = clean(item["sense"])
            if row["word"] and row not in translations:
                translations.append(row)
        if translations:
            self.rest["translations"] = translations
        self.borrowed = ""

    def dump(self):
        record = {}
        if self.senses:
            record["senses"] = self.senses
        record |= self.rest
        if self.forms:
            record["forms"] = self.forms
        if self.borrowed:
            record["forms_from"] = self.borrowed
        if self.expressions:
            record["expressions"] = self.expressions
        if self.analyses:
            record["targets"] = list(dict.fromkeys(x["target"] for x in self.analyses))
            record["analyses"] = [{"target": x["target"], "tags": x["tags"]} for x in self.analyses]
        return json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode()


def read(archive, edition, settings):
    with zipfile.ZipFile(archive) as source, source.open(edition + ".jsonl.gz") as packed, gzip.open(packed) as stream:
        for line in io.TextIOWrapper(stream, encoding="utf-8"):
            yield Article(json.loads(line), edition, settings)


def learnt(archive, language, folder):
    """The model of compare_editions.py: nouns whose tables are complete and equal in both editions."""
    paths = []
    with zipfile.ZipFile(archive) as source:
        for edition in (language, "en"):
            paths.append(Path(folder) / f"{edition}.jsonl.gz")
            paths[-1].write_bytes(source.read(paths[-1].name))
    one, two = map(compare.read, paths)
    for path in paths:
        path.unlink()
    model = SuffixModel(compare.NOUN)
    for key in sorted(one.keys() & two.keys()):
        word, kind = key
        joined = compare.pair(one[key], two[key]) if kind == "noun" and " " not in word else None
        if joined and joined[0]:
            shared = {slot: joined[1][slot] & joined[2][slot] for slot in joined[1].keys() & joined[2].keys()}
            if all(shared.get(slot) for slot in compare.NOUN):
                model.add(word, joined[0], shared)
    return model


def complete(articles, model, stats):
    """Fills missing tables. Returns {article: [(number, case, form)]} of the forms made by analogy."""
    made = {}
    words = defaultdict(list)
    for article in articles:
        if article.senses:
            words[article.word, "noun" if article.pos == "name" else article.pos].append(article)
    for (word, pos), group in words.items():
        if pos not in ("noun", "adj", "verb"):
            continue
        for article in group:
            if article.table:
                continue
            same = [x for x in group if x.edition == article.edition]
            others = [x for x in group if x.edition != article.edition and x.table and not x.borrowed]
            if len(same) == 1 and len(others) == 1 and (not article.gender or not others[0].gender or article.gender == others[0].gender):
                article.forms += [x for x in others[0].forms if in_table(x) and x not in article.forms]
                article.borrowed = others[0].edition
                stats["tables from the other edition"] += 1
            elif not others and pos == "noun" and article.gender and word.isalpha() and \
                    not {"indeclinable", "plural-only", "singular-only", "abbreviation"} & (
                        {*article.rest.get("features", [])} | {t for s in article.senses for t in s.get("tags", [])}):
                if table := model.guess(word, article.gender, *STRICT):
                    if word in table["singular", "nominative"]:
                        made[article] = sorted((n, c, form) for (n, c), forms in table.items() for form in forms)
                        stats["tables by analogy"] += 1
    return made


def build(archive, settings, target, folder):
    language, letters, simple = settings["code"], settings["letters"], settings["simple"]
    if (ROOT / "languages" / language / "fixes.csv").is_file():
        settings["corrections"] = Corrections(language=language, fill=True)
    settings["patterns"] = {edition: re.compile(text) for edition, text in settings["forms"].items()}
    stats = Counter()
    articles = [x for edition in (language, "en") for x in read(archive, edition, settings)]
    stats["records read"] = len(articles)
    main = {}
    for article in articles:
        if article.senses:
            main.setdefault((article.word, article.edition), article)
    for article in articles:
        if article.expressions and (home := main.get((article.word, article.edition))) and home is not article:
            home.expressions += article.expressions
            article.expressions = []
    made = complete(articles, learnt(archive, language, folder), stats)
    defined = {x.word for x in articles if x.senses}
    surface = defaultdict(set)
    for article in articles:
        if article.senses:
            for form in article.forms:
                if in_table(form) and form["form"] != article.word and " " not in form["form"]:
                    surface[form["form"]].add(article.word)
        for _, _, form in made.get(article, ()):
            if form != article.word:
                surface[form].add(article.word)
    kept = []
    for article in articles:
        # A page such as "ženami" says nothing that the table of "žena" does not say.
        known = surface.get(article.word, ())
        # When the base word has no entry, the page itself is all there is.
        alone = [x["text"] for x in article.analyses if x["target"] not in defined]
        article.analyses = [x for x in article.analyses if x["target"] in defined and x["target"] not in (article.word, *known)]
        if alone and not article.senses and not article.analyses and not known and article.word not in defined:
            article.senses = [{"definition": x, "sense_index": str(n)} for n, x in enumerate(dict.fromkeys(alone), 1)]
            stats["forms of a word without an entry"] += 1
        if article.senses or article.analyses:
            kept.append(article)
    kept.sort(key=lambda x: (canonical(x.word).encode(), x.word.encode(), x.edition == "en"))
    kinds = [x for x, _ in sorted(Counter(x.pos for x in kept).items(), key=lambda x: (-x[1], x[0]))]
    titles = defaultdict(list)
    for number, article in enumerate(kept, 1):
        titles[article.word].append(varint(number) + varint(kinds.index(article.pos) << 1 | (article.edition == language)))
    with closing(sqlite3.connect(target)) as out:
        out.executescript("""
            PRAGMA page_size=4096;
            PRAGMA journal_mode=OFF;
            CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT NOT NULL) WITHOUT ROWID;
            CREATE TABLE word(plain TEXT NOT NULL,marks TEXT NOT NULL,exact TEXT NOT NULL,entries BLOB NOT NULL,
                PRIMARY KEY(plain,marks,exact)) WITHOUT ROWID;
            CREATE TABLE surface(form TEXT PRIMARY KEY,lemmas TEXT NOT NULL) WITHOUT ROWID;
            CREATE TABLE article(first INTEGER PRIMARY KEY,lengths BLOB NOT NULL,links BLOB,payload BLOB NOT NULL);
            CREATE TABLE paradigm(first INTEGER PRIMARY KEY,lengths BLOB NOT NULL,payload BLOB NOT NULL);
            CREATE TABLE extra(first INTEGER PRIMARY KEY,lengths BLOB NOT NULL,payload BLOB NOT NULL);
        """)
        out.executemany("INSERT INTO meta VALUES(?,?)", sorted({
            "schema": SCHEMA, "headword_language": language, "letters": letters, "simple": simple,
            "kinds": json.dumps(kinds), "dumps": settings["dumps"],
            "attribution": f"LinguaWiki. Adapted from the contributors of Wiktionary ({settings['name']} entries of the editions "
                           f"https://{language}.wiktionary.org/ and https://en.wiktionary.org/), CC BY-SA 4.0 "
                           "https://creativecommons.org/licenses/by-sa/4.0/ . The history of each page lists its authors. "
                           "Tables missing in one edition may come from the other, and some noun forms were made by analogy. Both are marked.",
        }.items()))
        rows = []
        for word, entries in titles.items():
            key = canonical(word)
            rows.append((*split_letters(key, letters, simple), "" if word == key else word, b"".join(entries)))
        rows.sort(key=lambda x: tuple(part.encode() for part in x[:3]))
        out.executemany("INSERT INTO word VALUES(?,?,?,?)", rows)
        numbers = {article: n for n, article in enumerate((x for x in kept if x in made), 1)}
        write_chunks(out, "extra", (json.dumps(
            [[form, NUMBERS.index(n) * 7 + CASES.index(c), "", 1] for n, c, form in made[article]],
            ensure_ascii=False, separators=(",", ":")).encode() for article in numbers))
        out.executemany("INSERT INTO surface VALUES(?,?)", (
            (form, "\n".join(shorten(form, x) for x in sorted(surface[form]))) for form in sorted(surface)))
        write_chunks(out, "article", (x.dump() for x in kept), {
            number: varint(0) + varint(numbers[article]) + varint(0) + varint(0)
            for number, article in enumerate(kept, 1) if article in numbers})
        out.commit()
        out.execute("VACUUM")
        if out.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            raise ValueError("Integrity check failed")
    stats |= {"words": len(titles), "words with a definition": len(defined), "records": len(kept),
              "definitions": sum(len(x.senses) for x in kept), "forms that lead to a word": len(surface),
              "translations": sum(len(x.rest.get("translations", ())) for x in kept),
              "nouns, adjectives and verbs without a table": sum(x.pos in ("noun", "name", "adj", "verb") and bool(x.senses)
                                                                and not x.table and not x.borrowed and x not in made for x in kept)}
    if corrections := settings.get("corrections"):
        stats |= {f"corrections: {name}": n for name, n in corrections.summary().items()}
    return dict(stats)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("extraction", type=Path, help="ZIP file written by extract_pair.py")
    parser.add_argument("--language", required=True)
    parser.add_argument("--out", type=Path, required=True)
    options = parser.parse_args()
    temporary = options.out.with_name(options.out.name + ".tmp")
    temporary.unlink(missing_ok=True)
    try:
        stats = build(options.extraction, load(options.language), temporary, options.out.parent)
        temporary.replace(options.out)
    finally:
        temporary.unlink(missing_ok=True)
    print(json.dumps(stats, indent=2))


if __name__ == "__main__":
    main()
