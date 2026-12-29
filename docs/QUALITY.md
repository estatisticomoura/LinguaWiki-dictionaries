# Quality and known limits

## What was measured

Agreement was measured by hiding complete Wiktionary tables, asking the engine to rebuild
them and comparing. Half of the words were reserved for the final measurement.

| Nouns (reserved half) | Entries tested | Entries predicted | Cells that agree | Tables with no difference |
|---|---|---|---|---|
| Words outside SGJP | 2,884 | 1,312 | 99.87% | 98.78% |
| Expressions | 3,341 | 2,552 | 99.14% | 95.18% |

How to read this:

- It measures **agreement with Wiktionary**, not truth. Mistakes of Wiktionary count against
  the engine, and mistakes shared by both are invisible.
- The engine gives no answer for the other entries, which keep their gaps.
- The reserved half was seen while earlier versions of the rules were written. A new sample
  is needed before quoting these numbers as independent accuracy.
- `build_polish.py` recalculates them. See `build/polish/engine/report.json`.

Nouns with every applicable form:

| | Entries | Of 111,867 |
|---|---|---|
| In the base pack | 54,996 | 49.2% |
| After stage 2 | 90,211 | 80.6% |
| After stage 3 | 99,626 | 89.1% |

The last line also counts words that have only a singular or only a plural.

## What was not checked

- **No native speaker has reviewed the result.**
- Definitions were not reviewed. They are as good as the Wiktionary articles.
- Gaps in verbs, adjectives, pronouns and numerals are not filled by the engine.
- The mistakes found were compared with SGJP, which can also be wrong or stricter than usage.
- Extraction from wiki text is never perfect. Unusual templates may lose information.

## Mistakes found in the sources

The comparison led to 1,668 corrected cells in 446 entries, listed in
[`pl-fixes.csv`](../tools/corrections/pl-fixes.csv). 1,639 of these cells were reported to
the two Wiktionaries. The column `reported` has the date.
