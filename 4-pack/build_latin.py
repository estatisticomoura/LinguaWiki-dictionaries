#!/usr/bin/env python3
"""Builds the Latin dictionary from English Wiktionary and from A Latin Dictionary, by Lewis and Short (1879).

    python3 4-pack/build_latin.py LinguaWiki-la-extraction.zip --lewis-short lat.ls.perseus-eng2.xml --out latin.sqlite

The first file is written by 1-extract/extract_pair.py --language la. The second one comes from
https://github.com/PerseusDL/lexica. The two works are never mixed: each one has its own article.
See languages/la/README.md and docs/PACK-FORMAT.md.
"""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
import csv
import gzip
import html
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
from build_pack import SCHEMA, shorten, varint, write_chunks  # noqa: E402
from build_pair import canonical, clean, split_letters  # noqa: E402
from language import load  # noqa: E402

EMPTY = {"", "-", "–", "—"}
CASES = {"nominative", "genitive", "dative", "accusative", "ablative", "vocative", "locative"}
PERSONS = {"first-person", "second-person", "third-person"}
PLACES = CASES | PERSONS | {"singular", "plural", "infinitive", "participle", "gerund", "supine", "comparative", "superlative"}
# Labels of a definition that tell the reader something. The others repeat the grammar at the top.
SAID = {"transitive", "intransitive", "reflexive", "impersonal", "figuratively", "poetic", "Medieval-Latin", "Late-Latin", "New-Latin",
        "Ecclesiastical", "Old-Latin", "Vulgar-Latin", "Contemporary-Latin", "Renaissance-Latin", "Classical-Latin", "post-classical",
        "in-plural", "obsolete", "archaic", "rare", "vulgar", "slang", "humorous", "derogatory", "Christianity", "law", "grammar",
        "rhetoric", "medicine", "military", "astronomy", "mathematics", "biology", "botany", "zoology", "anatomy", "nautical"}
# "amātus + present active indicative of sum" is written in full.
SUM = {"present indicative": "sum es est sumus estis sunt", "imperfect indicative": "eram erās erat erāmus erātis erant",
       "future indicative": "erō eris erit erimus eritis erunt", "present subjunctive": "sim sīs sit sīmus sītis sint",
       "imperfect subjunctive": "essem essēs esset essēmus essētis essent"}
COMPOUND = re.compile(r"(\S+)us \+ (\w+) active (\w+) of sum")
INFLECTION = re.compile(r"\{\{(?:inflection of|infl of|inflected form of)\|la\|([^{}]*)\}\}")
SHORT_TAGS = {"1": "first-person", "2": "second-person", "3": "third-person", "s": "singular", "p": "plural", "perf": "perfect",
              "plup": "pluperfect", "pluperf": "pluperfect", "futr": "future", "fut": "future", "actv": "active", "act": "active",
              "indc": "indicative", "ind": "indicative", "indic": "indicative", "subj": "subjunctive", "sub": "subjunctive", "inf": "infinitive"}


def bare(text):
    """The word without the marks of long and short vowels. Every other sign stays, as in "aër"."""
    kept = "".join(c for c in unicodedata.normalize("NFD", text) if c not in "\u0304\u0306\u0361\u035c\u0302")
    return unicodedata.normalize("NFC", kept)


def fold(text):
    """How a form is searched: no signs, and u and i also for v and j."""
    plain = "".join(c for c in unicodedata.normalize("NFD", canonical(text)) if not unicodedata.combining(c))
    return plain.replace("v", "u").replace("j", "i").replace("æ", "ae").replace("œ", "oe")


def unquoted(text):
    """Without the quotation marks around the whole text, even when one of the two is missing."""
    marks = "\"“”"
    if text[:1] in marks and sum(x in marks for x in text[1:]) == (text[-1:] in marks):
        text = text[1:]
        return (text[:-1] if text[-1:] in marks else text).strip()
    return text


ENGLISH = set("the of and to for with by this that you he was were from them their are have not who which him our your she".split())
REMARK = re.compile(r"translat|edited|quoted|corrected|apud |senarius|septenarius|DMLBS|Source", re.I)


def in_english(text):
    return len([word for word in re.findall(r"[a-z]+", text.lower()) if word in ENGLISH]) > 1


def quotation(text, last, meaning, dated):
    """The words quoted and what they mean.

    The extractor takes the last line of a quotation for its transcription in Latin letters, as if it were Greek.
    In the older quotations, with no source of their own, the line before it names the author instead.
    """
    if not last or last in text or REMARK.search(last) or REMARK.search(text):
        return text, meaning
    if in_english(last):
        return (text, last) if not meaning and not in_english(text) else (text, meaning)
    if not meaning or in_english(text):
        return text, meaning
    return (f"{text} {last}" if dated else last), meaning


class Wiktionary:
    """One record of English Wiktionary."""
    edition = "en"

    def __init__(self, record):
        self.word = clean(record["word"])
        head = (record.get("head_templates") or [{"name": "", "expansion": ""}])[0]
        self.participle = head["name"] == "la-part"
        self.pos = "participle" if self.participle else record.get("pos", "unknown")
        self.head = next((clean(x["form"]) for x in record.get("forms", []) if "canonical" in x.get("tags", [])
                          and bare(clean(x["form"])) == self.word), self.word)
        self.rest = {}
        if self.head != self.word:
            self.rest["head"] = self.head
        self.describe(clean(head.get("expansion")))
        self.forms = []
        for form in record.get("forms", []):
            tags = form.get("tags", [])
            word = clean(form.get("form")).lstrip("*")
            if form.get("source") and not re.search(r"_|û|declension", word) and tags and word not in EMPTY and not {"table-tags", "inflection-template", "class"} & set(tags):
                tags = sorted(x for x in tags if x != "error-unrecognized-form")
                rows = [{"form": word, "tags": tags}]
                if (found := COMPOUND.fullmatch(word)) and f"{found[2]} {found[3]}" in SUM:
                    places = [(person, number) for number in ("singular", "plural") for person in ("first-person", "second-person", "third-person")]
                    rows = [{"form": found[1] + ("us " if number == "singular" else "ī ") + verb, "tags": [*tags, person, number]}
                            for (person, number), verb in zip(places, SUM[f"{found[2]} {found[3]}"].split())]
                self.forms += [x for x in rows if x not in self.forms]
        self.senses, self.analyses = [], []
        for number, sense in enumerate(record.get("senses", []), 1):
            self.add(number, sense)
        if not self.senses and not self.analyses:
            # Most participles without a definition say of which verb they come in the etymology.
            origin = clean(record.get("etymology_text")).split(". ")[0]
            if self.participle and "articiple" in origin:
                self.senses.append({"definition": origin.rstrip("."), "sense_index": "1"})
        sounds = []
        for sound in record.get("sounds", []):
            if ipa := clean(sound.get("ipa")).strip("[]/"):
                note = " ".join([*sound.get("tags", []), sound.get("note", "")])
                place = "Classical" if "Classical" in note else "Ecclesiastical" if "Ecclesiastical" in note else clean(note.replace("-", " "))
                if (row := [f"/{ipa}/", [place] if place else []]) not in sounds:
                    sounds.append(row)
        if sounds:
            self.rest["pronunciations"] = sounds
        if etymology := clean(record.get("etymology_text")):
            self.rest["etymology"] = etymology

    def describe(self, text):
        """"amō (present infinitive amāre, perfect active amāvī); first conjugation" becomes two lines at the top."""
        inside = re.search(r"\(([^()]*(?:\([^()]*\)[^()]*)*)\)", text)
        parts = [self.head]
        for part in inside[1].split(", ") if inside else ():
            for label in ("present infinitive ", "perfect active ", "supine ", "future active participle ", "genitive ", "feminine ", "neuter "):
                if part.startswith(label) and not (label == "feminine " and self.pos in ("noun", "name")):
                    parts.append(part.removeprefix(label))
        if len(parts) > 1:
            self.rest["principal"] = ", ".join(parts)
        kind = text.rpartition("); ")[2] if "); " in text else ""
        if kind and "(" not in kind:
            self.rest["class"] = re.sub(r" (?:adjective|participle|noun)$", "", kind)
        before = text.partition(" (")[0].split()
        names = {"m": "masculine", "f": "feminine", "n": "neuter", "pl": "plural-only", "sg": "singular-only"}
        if self.pos in ("noun", "name") and (found := [names[x] for x in before[1:] if x in names]):
            self.rest["features"] = found

    def add(self, number, sense):
        definition = clean("; ".join(clean(x) for x in sense.get("glosses", []) if clean(x)))
        if not definition or "no-gloss" in sense.get("tags", []):
            return
        links = [bare(clean(x["word"])) for x in sense.get("form_of", []) if clean(x.get("word"))]
        tags = [x for x in sense.get("tags", []) if x in PLACES | {"present", "future", "perfect", "imperfect", "pluperfect", "active", "passive",
                "indicative", "subjunctive", "imperative", "masculine", "feminine", "neuter"}]
        if links and PLACES & set(tags) and not self.participle:
            self.analyses += [{"target": word, "tags": tags, "text": definition} for word in links if word != self.word]
            return
        said = [x.replace("-", " ") for x in sense.get("tags", []) if x in SAID]
        if said and not definition.startswith("("):
            definition = f"({', '.join(said)}) {definition}"
        item = {"definition": definition, "sense_index": str(number)}
        examples = []
        for example in sense.get("examples", []):
            text, meaning = quotation(clean(example.get("text")), clean(example.get("roman")),
                                      clean(example.get("english") or example.get("translation")), bool(example.get("ref")))
            text, meaning = unquoted(text), unquoted(meaning)
            if text and not text.startswith(("Synonym", "Antonym", "Near-synonym", "Coordinate term", "Hypernym", "Hyponym")):
                line = text + (f"\n“{meaning}”" if meaning and "please add" not in meaning else "")
                if {"text": line} not in examples:
                    examples.append({"text": line})
        if examples:
            item["examples"] = examples
        self.senses.append(item)

    def dump(self):
        record = ({"senses": self.senses} if self.senses else {}) | self.rest
        if self.forms:
            record["forms"] = self.forms
        if self.analyses:
            record["targets"] = list(dict.fromkeys(x["target"] for x in self.analyses))
            record["analyses"] = [{"target": x["target"], "tags": x["tags"]} for x in self.analyses]
        return json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode()


GRAMMAR = set("""a ab abl abs absol acc act ad adj adv advv al and class collect comp conj constr cum dat de dep dim ellipt em ex fem fin
    foll freq fut gen gerund ib id imper imperf impers in indic inf init instr interj loc masc med n ne neut neutr nom num ob obj of or part
    partt pass perf pers plqpf plup plur poet poss possess prep pres pro pron quod rare rarely reflex rel se si sing sq sub subj subst
    sup supine sync the transf trop usu ut v verb voc with without d""".split())


ENDINGS = {
    "1": ("first declension", "feminine", {"singular": "a ae ae am ā a", "plural": "ae ārum īs ās īs ae"}),
    "4": ("fourth declension", "masculine", {"singular": "us ūs uī um ū us", "plural": "ūs uum ibus ūs ibus ūs"}),
    "2 neuter plural": ("second declension", "neuter", {"plural": "a ōrum īs a īs a"}),
}


def read_fixes(path):
    fixes = defaultdict(list)
    if path.exists():
        with path.open(encoding="utf-8", newline="") as stream:
            for row in csv.DictReader(stream):
                fixes[row["word"]].append(row)
    return fixes


def correct(article, fix):
    """Applies one row of fixes.csv. False when Wiktionary no longer has the mistake."""
    rest, what, old, new = article.rest, fix["what"], fix["old"], fix["new"]
    if fix["principal"] and rest.get("principal") != fix["principal"]:
        return False
    if what in ("gender", "class", "head", "principal"):
        if what == "gender":
            if article.pos not in ("noun", "name"):
                return False
            others = [x for x in rest.get("features", []) if x not in ("masculine", "feminine", "neuter")]
            before, after, key = rest.get("features"), [new, *others], "features"
        else:
            before, after, key = article.head if what == "head" else rest.get(what), new, what
        if what == "head":
            article.head = new
        rest[key] = after
        return before != after
    if what == "table":
        kind, gender, endings = ENDINGS[old]
        forms = [{"form": new + ending, "tags": sorted([case, number])} for number, line in endings.items() for case, ending in
                 zip(("nominative", "genitive", "dative", "accusative", "ablative", "vocative"), line.split())]
        changed = forms != article.forms
        article.forms = forms
        rest |= {"class": kind, "principal": f"{forms[0]['form']}, {forms[1]['form']}", "features": [gender, *(["plural-only"] if len(endings) == 1 and "plural" in endings else [])]}
        article.head = forms[0]["form"]
        if article.head != article.word:
            rest["head"] = article.head
        return changed
    before = [x["form"] for x in article.forms], article.head
    if what.startswith("vowels"):
        article.head = re.sub("^" + old, new, article.head)
        rest["head"] = article.head
        if "principal" in rest:
            rest["principal"] = re.sub(r"\b" + old, new, rest["principal"])
        if what == "vowels":
            rest.pop("pronunciations", None)
        old = "^" + old
    article.forms = [x | {"form": form} for x in article.forms if (form := re.sub(old, new, x["form"]))]
    return before != ([x["form"] for x in article.forms], article.head)


def grammatical(text):
    """Whether words in italics only name a case or a tense, as in "gen. plur.". The rest are meanings."""
    words = re.findall(r"[^\W\d_]+", text.lower())
    return all(x in GRAMMAR for x in words)


def marked(text):
    """Text of Lewis and Short with <b> for the meanings and <i> for the Latin quotations."""
    text = re.sub(r"<(?:cb|pb|lb)[^>]*>", "", text)
    text = re.sub(r"<quote[^>]*>(.*?)</quote>", "\x03\\1\x04", text, flags=re.S)
    text = re.sub(r'<hi rend="ital">(.*?)</hi>', lambda m: m[1] if grammatical(re.sub("<[^>]*>", "", m[1])) else f"\x01{m[1]}\x02", text, flags=re.S)
    text = html.unescape(re.sub(r"<[^>]*>", "", text)).replace("<", "‹").replace(">", "›")
    # A quotation is one style, also when a word inside it was in italics.
    text = re.sub("\x03([^\x04]*)\x04", lambda m: "\x03" + re.sub("[\x01\x02]", "", m[1]) + "\x04", text)
    text = clean(text.replace("^", "").replace("_", ""))
    for old, new in ("\x01", "<b>"), ("\x02", "</b>"), ("\x03", "<i>"), ("\x04", "</i>"):
        text = text.replace(old, new)
    return re.sub(r"<(b|i)>(\s*)</\1>", r"\2", text).strip(" —-")


class LewisShort:
    """One article of Lewis and Short, with its own text."""
    edition = "la"
    analyses, forms = (), ()

    def __init__(self, key, body):
        first = re.search(r"<orth[^>]*>(.*?)</orth>", body, re.S)
        spelled = clean(html.unescape(re.sub(r"<[^>]*>", "", first[1]))) if first else re.sub(r"\d+$", "", key)
        spelled = unicodedata.normalize("NFC", spelled.replace("ў", "y").replace("Ў", "Y").replace("-", "").replace("^", "").replace("_", ""))
        spelled = re.sub(r"[†*=?!.,:;\[\]()]", "", spelled).strip()
        self.word = bare(spelled)
        self.head = unicodedata.normalize("NFC", unicodedata.normalize("NFD", spelled).replace("\u0306", ""))
        pieces = re.split(r'<sense level="(\d+)" n="([^"]*)"[^>]*>', body)
        opening = pieces[0]
        rows = [(int(pieces[i]), pieces[i + 1], pieces[i + 2]) for i in range(1, len(pieces) - 2, 3)]
        # The first sense only goes on with the opening.
        if rows:
            opening += rows.pop(0)[2]
        self.text = [[0, "", marked(opening)]] + [[level, html.unescape(n), text] for level, n, raw in rows if (text := marked(raw))]
        grammar = clean(html.unescape(re.sub(r"<[^>]*>", "", " ".join(re.findall(r"<pos[^>]*>.*?</pos>", opening, re.S)))))
        self.pos = next((pos for start, pos in (("v.", "verb"), ("P. a", "participle"), ("Part", "participle"), ("adj", "adj"), ("adv", "adv"),
                         ("prep", "prep"), ("conj", "conj"), ("interj", "intj"), ("num", "num"), ("pron", "pron")) if grammar.startswith(start)), "")
        if not self.pos:
            self.pos = "name" if self.word[:1].isupper() else "noun" if "<gen" in opening else "unknown"

    @property
    def senses(self):
        return self.text

    def summary(self):
        for _, _, text in self.text:
            plain = re.sub(r"<i>.*?</i>", "", text)
            found = [re.sub(r"</?b>", "", x).strip(" ,;:.—") for x in re.findall(r"<b>.*?</b>", plain)]
            found = [y for x in found for y in x.split("; ") if len(y) > 1 and not grammatical(y)]
            if found:
                return ", ".join(dict.fromkeys(found))[:200]
        return re.sub(r"</?[bi]>", "", self.text[0][2])[:200]

    def dump(self):
        record = {"senses": [{"definition": self.summary()}], "text": self.text}
        if self.head != self.word:
            record["head"] = self.head
        return json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode()


def lewis_short(path):
    source = path.read_text(encoding="utf-8")
    for found in re.finditer(r"<entryFree ([^>]*)>(.*?)</entryFree>", source, re.S):
        article = LewisShort(re.search(r'key="([^"]*)"', found[1])[1], found[2])
        if article.word and article.text[0][2]:
            yield article


def place(article, titles, common, words):
    """Puts an article of Lewis and Short under the title that Wiktionary gives to the same word: Juno under Iuno."""
    move(article, titles, common)
    # When the text does not say the class clearly, the other work does.
    kinds = {x.pos for x in words.get(article.word, ())}
    if len(kinds) == 1 and (article.pos == "unknown" or article.pos not in kinds and kinds & {"pron", "conj", "prep", "num", "intj", "det"}):
        article.pos = kinds.pop()


def move(article, titles, common):
    if article.word in common:
        return
    same = [x for x in titles.get(fold(article.word), ()) if x[:1].isupper() == article.word[:1].isupper()]
    if chosen := next((x for x in same if x in common), next(iter(same), None)):
        article.word = chosen


def contracted(archive, words, surface, corrected):
    """Forms such as amasset, for amavisset. Wiktionary has a page for each, but few tables show them."""
    added = 0
    with zipfile.ZipFile(archive) as source, source.open("en-forms.jsonl.gz") as packed, gzip.open(packed) as stream:
        for line in io.TextIOWrapper(stream, encoding="utf-8"):
            title, section = json.loads(line)
            if "|verb form" not in section:
                continue
            head = re.search(r"\|head=([^|}]*)", section)
            for found in INFLECTION.finditer(section):
                parts = [x for x in found[1].split("|") if "=" not in x]
                lemma = bare(clean(re.sub(r"[\[\]]|#.*", "", parts[0])))
                # The page of a wrong form is as wrong as the table.
                if lemma in corrected or lemma in surface.get(fold(title), ()):
                    continue
                verbs = [x for x in words.get(lemma, ()) if x.pos == "verb" and x.forms]
                for group in "|".join(parts[2:]).split("|;|"):
                    tags = sorted({SHORT_TAGS.get(x, x) for x in group.split("|")})
                    if len(verbs) != 1 or not {"perfect", "pluperfect"} & set(tags) or set(tags) - set(SHORT_TAGS.values()):
                        continue
                    word = clean(head[1]) if head and bare(clean(head[1])) == title else title
                    verbs[0].forms.append({"form": word, "tags": [*tags, "contracted"]})
                    added += 1
    return added


def build(archive, dictionary, settings, target, only=None):
    """With only, a set of titles, the pack is a small sample."""
    letters, simple = settings["letters"], settings["simple"]
    stats = Counter()
    with zipfile.ZipFile(archive) as source, source.open("en.jsonl.gz") as packed, gzip.open(packed) as stream:
        articles = [Wiktionary(json.loads(line)) for line in io.TextIOWrapper(stream, encoding="utf-8")]
    if only:
        articles = [x for x in articles if x.word in only]
    fixes = read_fixes(ROOT / "languages/la/fixes.csv")
    done = set()
    for article in articles:
        if article.senses:
            for number, fix in enumerate(fixes.get(article.word, ())):
                if correct(article, fix):
                    done.add((article.word, number))
    stats["corrections"] = len(done)
    if not only:
        stats["corrections without effect"] = sum(map(len, fixes.values())) - len(done)
        for word, rows in fixes.items():
            for number, fix in enumerate(rows):
                if (word, number) not in done:
                    print("no effect:", word, fix["what"], fix["old"], fix["new"], file=sys.stderr)
    words, titles = defaultdict(list), defaultdict(list)
    for article in articles:
        if article.senses:
            words[article.word].append(article)
    for title in words:
        titles[fold(title)].append(title)
    # "jam" only says that it is another spelling of "iam".
    common = {title for title, group in words.items()
              if not all(re.match(r"(?:\([^)]*\) )?[a-zA-Z ]*(?:spelling|form) of ", x["definition"]) for a in group for x in a.senses)}

    def surfaces():
        found = defaultdict(set)
        for article in articles:
            if article.senses:
                for form in article.forms:
                    if " " not in form["form"] and bare(form["form"]) != article.word:
                        found[fold(form["form"])].add(article.word)
        return found
    stats["contracted forms"] = contracted(archive, words, surfaces(), fixes.keys())
    surface = surfaces()
    old = list(lewis_short(dictionary))
    if only:
        plain = {fold(x) for x in only}
        old = [x for x in old if fold(x.word) in plain]
    for article in old:
        place(article, titles, common, words)
    stats["titles only in Lewis and Short"] = len({x.word for x in old} - words.keys())
    kept = []
    for article in articles:
        known = surface.get(fold(article.word), ())
        article.analyses = [x for x in article.analyses if x["target"] in words and x["target"] not in known]
        if article.senses or article.analyses:
            kept.append(article)
    kept += old
    kept.sort(key=lambda x: (canonical(x.word).encode(), x.word.encode(), x.edition == "la"))
    kinds = [x for x, _ in sorted(Counter(x.pos for x in kept).items(), key=lambda x: (-x[1], x[0]))]
    entries = defaultdict(list)
    for number, article in enumerate(kept, 1):
        entries[article.word].append(varint(number) + varint(kinds.index(article.pos) << 1 | (article.edition == "la")))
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
            "schema": SCHEMA, "headword_language": "la", "letters": letters, "simple": simple, "kinds": json.dumps(kinds),
            "dumps": settings["dumps"],
            "attribution": "LinguaWiki. Adapted from the contributors of English Wiktionary (Latin entries, https://en.wiktionary.org/) and from "
                           "Charlton T. Lewis and Charles Short, A Latin Dictionary (1879), digital edition of the Perseus Digital Library "
                           "(http://www.perseus.tufts.edu/, https://github.com/PerseusDL/lexica). CC BY-SA 4.0 "
                           "https://creativecommons.org/licenses/by-sa/4.0/ . The history of each Wiktionary page lists its authors.",
        }.items()))
        rows = []
        for word, data in entries.items():
            key = canonical(word)
            rows.append((*split_letters(key, letters, simple), "" if word == key else word, b"".join(data)))
        rows.sort(key=lambda x: tuple(part.encode() for part in x[:3]))
        out.executemany("INSERT INTO word VALUES(?,?,?,?)", rows)
        out.executemany("INSERT INTO surface VALUES(?,?)", (
            (form, "\n".join(shorten(form, x) for x in sorted(surface[form]))) for form in sorted(surface)))
        write_chunks(out, "article", (x.dump() for x in kept), {})
        out.commit()
        out.execute("VACUUM")
        if out.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            raise ValueError("Integrity check failed")
    stats |= {"words": len(entries), "records": len(kept), "articles of Lewis and Short": len(old),
              "definitions of Wiktionary": sum(len(x.senses) for x in kept if x.edition == "en"),
              "forms in tables": sum(len(x.forms) for x in kept), "forms that lead to a word": len(surface)}
    return dict(stats)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("extraction", type=Path)
    parser.add_argument("--lewis-short", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--only", nargs="+", metavar="WORD", help="make a small sample with these titles")
    options = parser.parse_args()
    temporary = options.out.with_name(options.out.name + ".tmp")
    temporary.unlink(missing_ok=True)
    try:
        stats = build(options.extraction, options.lewis_short, load("la"), temporary, options.only and set(options.only))
        temporary.replace(options.out)
    finally:
        temporary.unlink(missing_ok=True)
    print(json.dumps(stats, indent=2))


if __name__ == "__main__":
    main()
