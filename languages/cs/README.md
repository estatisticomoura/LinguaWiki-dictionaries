# Czech

The first pack was made on 30 December 2026: 75,145 titles with a definition, 129,994 definitions, 243,546
translations and 563,702 inflected forms, in 25 MB.

## Sources

Czech and English Wiktionary, dumps of 1 December 2026. Together they define about 70,600 titles, not counting pages
of inflected forms and similar.
Only 21,500 are in both, so joining them more than doubles the dictionary.

## What is special

- Czech Wiktionary writes each form of a table in a parameter of a template, so the tables are read
  from the parameters by `1-extract/tables_cs.py`.
- English Wiktionary builds its tables with rules, from the gender and the pattern of the word.
- About 13,500 nouns have a table in both. The two kinds of table make different mistakes, so each
  edition checks the other.
- No reference dictionary is used. MorfFlex has a non-commercial licence.

## Corrections

`fixes.csv` has 475 forms, in the format described in [CORRECTIONS.md](../../docs/CORRECTIONS.md). A rule stops acting when
Wiktionary no longer has the wrong form. See [QUALITY.md](../../docs/QUALITY.md) for how they were chosen.

## Repeat the pack

```bash
python3 1-extract/extract_pair.py --language cs
```

| File in the result | Content |
|---|---|
| `cs.jsonl.gz`, `en.jsonl.gz` | Every record of each edition |
| `lists/probable-errors-cs.csv`, `lists/probable-errors-en.csv` | Forms that are probably wrong. A person has to check each one before reporting it |
| `lists/undecided.csv` | The editions disagree and nothing decides |
| `lists/different-tables.csv` | So many differences that they are probably two words |
| `lists/recent-edits-cs.csv`, `lists/recent-edits-en.csv` | Entries that may have been spoiled just before the dump |
| `report.json` | Files used, counts and problems of the extraction |

Then build the pack from the ZIP file, in about a minute:

```bash
python3 4-pack/build_pair.py LinguaWiki-cs-extraction.zip --language cs --out cs.sqlite
python3 read_pack.py cs.sqlite žena
```

The same ZIP file gives the same pack with the same versions of Python, SQLite and zlib.
