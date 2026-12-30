# Pack format

The dictionary is a SQLite database, compressed with gzip for download. Its schema is
`linguawiki.compact.v1`, written by `4-pack/build_pack.py` for Polish, by `4-pack/build_latin.py` for
Latin and by `4-pack/build_pair.py` for the other languages.

## Layout

| Table | Content |
|---|---|
| `word` | One row per headword, sorted, without secondary index. `plain` is the normalized spelling without special letters, `marks` says where they were, `exact` is filled only when capitals or spaces differ. `entries` lists entry numbers, part of speech and edition as varints. |
| `article` | Consecutive entries in 64 KiB blocks, their lengths and their links: paradigm, supplement, flags, gaps. |
| `paradigm`, `extra` | Reference paradigms and supplementary noun forms, also in 64 KiB blocks. |
| `surface` | Form to headwords. In Polish only the supplementary forms, in the others every form of a table. |
| `meta` | Schema, language, attribution, licences and the list of parts of speech. |

In `article`, the lowest flag bit means that the source records no plural.

`letters` and `simple` in `meta` say which letters lose their sign and what they become. Without them the letters
are the Polish ones. A mark is the character `0x30 + step × position + turn`. `turn` tells apart the letters that become
the same one, as é and ě, and `step` is the largest number of such letters, at least 2.

Numbers written as varints use seven bits per byte, lowest first. Text in blocks is UTF-8
JSON compressed with zlib. An article may have `senses`, `forms`, `pronunciations`,
`translations`, `features` and `etymology`. `expressions` lists phrases that contain the word, `targets` and `analyses` say of which
word this is a form, and `forms_from` names the other edition when its table was used. Absent fields are empty. Each item of `senses`
has a `definition`, and usually examples and labels.

Latin has more fields. `head` is the word with its long vowels, `principal` the forms that give all the others and
`class` the declension or conjugation. In `pronunciations`, the second item says Classical or Ecclesiastical. The edition `la`
is Lewis and Short: `text` has its paragraphs, each with a level, a number and a text where `<b>` marks the meanings and `<i>`
the quotations, and the only item of `senses` is a summary for lists. In `surface`, forms have no long vowels, and u and i also stand for v and j.

[`read_pack.py`](../read_pack.py) reads the format in about a hundred lines, with the standard
library only:

```bash
python3 read_pack.py build/pl/dictionary.sqlite kot
python3 read_pack.py build/pl/dictionary.sqlite kot --json
```

## Marks in the tables

- `*` follows a form built by rule or analogy. It disappears when one source records
  the same form in the same cell.
- `†` follows a form that SGJP accepts and the Wiktionary table does not have.
- `—` fills the plural of an entry whose source records none, with a note below.
- `…` still means missing data.

## Columns of supplement.csv

| Column | Meaning |
|---|---|
| `id` | Record number in the base pack |
| `lema`, `edicao` | Headword and edition |
| `numero`, `caso` | Number and case |
| `forma`, `uso` | Form and usage label |
| `origem` | Where the form came from |

| `origem` begins with | Origin |
|---|---|
| `direct`, `consensus` | SGJP or PoliMorf paradigm that agrees with the article |
| `20261213`, inside quotes | SGJP or PoliMorf of 2026-12-13 |
| `linked` | SGJP paradigm linked to the same noun in the other edition |
| `xml` | Pages of inflected forms that point to the headword |
| `rule`, `family`, `identity` | Rule or analogy. These get an asterisk |
| `title` | The headword itself, as nominative |
| anything else | Name of the SGJP paradigm used |
