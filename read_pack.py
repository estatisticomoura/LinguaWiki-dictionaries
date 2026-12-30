#!/usr/bin/env python3
"""Look up one word in a LinguaWiki pack. Also the shortest description of the format.

    python3 read_pack.py build/pl/dictionary.sqlite kot
    python3 read_pack.py build/pl/dictionary.sqlite kot --json
"""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
import unicodedata
import zlib

# Packs of other languages say theirs in the table meta.
LETTERS, SIMPLE = "ąćęłńóśźż", "acelnoszz"
CASES = ("nominative", "genitive", "dative", "accusative", "instrumental", "locative", "vocative")


def numbers(data):
    """Varints: seven bits per byte, lowest first."""
    value = shift = 0
    for byte in data:
        value |= (byte & 127) << shift
        shift += 7
        if byte < 128:
            yield value
            value = shift = 0


def links(data):
    """{position in the chunk: (paradigm, extra, flags, gaps)}"""
    result, at = {}, 0

    def number():
        nonlocal at
        end = at
        while data[end] > 127:
            end += 1
        value, = numbers(data[at:end + 1])
        at = end + 1
        return value

    while at < len(data):
        position, paradigm, extra, flags, size = (number() for _ in range(5))
        result[position] = paradigm, extra, flags, json.loads(data[at:at + size] or b"[]")
        at += size
    return result


class Pack:
    def __init__(self, path):
        self.db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
        self.meta = dict(self.db.execute("SELECT key,value FROM meta"))
        if self.meta.get("schema") != "linguawiki.compact.v1":
            raise ValueError("Not a linguawiki.compact.v1 pack")
        self.kinds = json.loads(self.meta["kinds"])
        self.letters, self.simple = self.meta.get("letters", LETTERS), self.meta.get("simple", SIMPLE)
        # How many letters may share one plain letter: é and ě are both an e.
        self.step = max(2, *map(self.simple.count, self.simple))

    def item(self, table, number):
        """One record of article, paradigm or extra, and its links."""
        first, lengths, payload, *link = self.db.execute(
            f"SELECT first,lengths,payload{',links' if table == 'article' else ''} FROM {table} "
            "WHERE first<=? ORDER BY first DESC LIMIT 1", (number,)).fetchone()
        sizes, n = list(numbers(zlib.decompress(lengths))), number - first
        start = sum(sizes[:n])
        value = json.loads(zlib.decompress(payload)[start:start + sizes[n]])
        return value, links(zlib.decompress(link[0])).get(n) if link and link[0] else None

    def lookup(self, word):
        key = " ".join(unicodedata.normalize("NFC", word).lower().split())
        plain = key.translate(str.maketrans(self.letters, self.simple))
        # Where each special letter is, in UTF-16, and which one it is of those with the same plain letter.
        marks = "".join(chr(0x30 + self.step * (len(key[:i].encode("utf-16-le")) // 2)
                            + self.simple[:self.letters.index(c)].count(self.simple[self.letters.index(c)]))
                        for i, c in enumerate(key) if c in self.letters)
        row = self.db.execute("SELECT entries FROM word WHERE plain=? AND marks=? AND exact=?",
                              (plain, marks, "" if key == word else word)).fetchone()
        values = list(numbers(row[0])) if row else []
        for number, code in zip(values[::2], values[1::2]):
            record, link = self.item("article", number)
            paradigm, extra, flags, _ = link or (0, 0, 0, [])
            yield {
                "edition": self.meta["headword_language"] if code & 1 else "en",
                "pos": self.kinds[code >> 1],
                "record": record,
                "no_plural_in_source": bool(flags & 1),
                "paradigm": self.item("paradigm", paradigm)[0] if paradigm else [],
                "added_forms": [
                    {"form": form, "number": "plural" if slot > 6 else "singular", "case": CASES[slot % 7],
                     "usage": usage, "generated": bool(generated)}
                    for form, slot, usage, generated in (self.item("extra", extra)[0] if extra else [])],
            }


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("pack", type=Path)
    parser.add_argument("word")
    parser.add_argument("--json", action="store_true", help="print everything the pack has")
    options = parser.parse_args()
    pack = Pack(options.pack)
    with closing(pack.db):
        entries = list(pack.lookup(options.word))
    if not entries:
        sys.exit("Word not found")
    if options.json:
        print(json.dumps(entries, ensure_ascii=False, indent=2))
        return
    for entry in entries:
        source = "Lewis and Short" if "text" in entry["record"] else entry["edition"] + ".wiktionary.org"
        print(f"\n{options.word}  [{entry['pos']}, {source}]")
        for n, sense in enumerate(entry["record"].get("senses", []), 1):
            print(f"  {n}. {sense.get('definition', '')}")
        for form in entry["added_forms"]:
            print(f"  + {form['number']} {form['case']}: {form['form']}{'*' if form['generated'] else ''}")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, sqlite3.Error) as error:
        sys.exit(f"Error: {error}")
