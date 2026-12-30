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
- `build.py` recalculates them. See `build/pl/engine/report.json`.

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
[`fixes.csv`](../languages/pl/fixes.csv). 1,639 of these cells were reported to
the two Wiktionaries. The column `reported` has the date.

## Czech

Czech has no reference dictionary here, so its forms were only compared between the two editions.

- 1,129 tables come from the other edition, because the one being read has none. The record says so.
- 149 noun tables were made by analogy. Hiding the tables of half of the nouns and making them from the other half
  gave 2,993 tables, of which 3 were wrong. Words without a table are less regular, so more mistakes are possible.
- Comparing the two editions gave 305 probable mistakes, 177 differences that the comparison could not decide and 44
  mistyped fields. A second AI, Gemini, judged them against the Czech Academy's online handbook. The clear cases
  became 475 corrections in `languages/cs/fixes.csv`. The 22 doubtful ones were left as the sources have them.
  **No Czech speaker has checked them.** One conclusion, about the vocative of *Hus*, was wrong when compared with
  the handbook, so others may be too.
- 6,442 nouns, adjectives and verbs still have no table.

## Latin

- The tables of 23,786 words were compared with the forms that LEMLAT gives for them, without long vowels. 23,598 agree, or 99.2%.
- The gender agrees in 12,224 nouns and differs in 132.
- English Wiktionary also has a page for most forms. 850,141 cells agree with these pages and 709 differ.
- The differences are not corrected yet. Some are mistakes of Wiktionary, some of LEMLAT, and some are only variants.
- **Nobody has checked the long vowels**, which LEMLAT does not record.
- Lewis and Short is a book of 1879, read by a machine. Its text keeps the mistakes of that reading.
