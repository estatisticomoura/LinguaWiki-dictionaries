# Corrections to inflection tables

Some Wiktionary tables contain misspellings or forms in the wrong cell. The mistakes found by
comparing the December 2026 dumps with SGJP were reported to both Wiktionaries, except 29 cells
with an empty `reported` column. Until each one is fixed there, `tools/build_compact_pack.py` corrects it while building the pack.

| File | Content |
|---|---|
| `tools/corrections/pl-fixes.csv` | 1,668 cells in 446 entries: the exact source form and its replacement |
| `tools/corrections/pl-second-forms.csv` | 332 accepted variants of 262 nouns that one Wiktionary omits |

## Fixes

A rule names the edition, headword, part of speech, grammatical tags and the exact wrong form.

| In the dump | Result | Status in the report |
|---|---|---|
| The wrong form is still there | Corrected | `fixed` |
| The suggested form is there | Nothing changes; the rule can be deleted | `adopted` |
| Something else is there | Nothing changes; the rule needs a look | `changed` |
| The entry is gone | Nothing changes | `entry missing` |

- An empty `corrected_form` removes a form. An empty `source_form` adds a missing one.
- When a whole column is shifted, a wrong form may be right in the next cell. Such a rule acts
  only while the mistake that shifted it is also present.
- A page that exists only for a misspelling ("genitive plural of …") leaves the word list. If the
  spelling is a good form of another word, search leads there.
- `reported` is empty for rules not yet sent to Wiktionary.

Every build writes `OUTPUT.corrections.csv`. To check a pack without building:

```bash
cd tools && python3 -m corrections PACK.sqlite
```

If an editor explains that a form was right, delete its line. `--no-corrections` builds the
pack as the source has it.

## Second forms

The app already joins the SGJP paradigm to the Wiktionary table, so 305 of the 332 variants
were visible before. The builder adds the others.

In the table, the Wiktionary form comes first. `†` follows a form that SGJP accepts and the
Wiktionary table does not have. Forms that SGJP marks `niepopr.` are now labelled *niepoprawna*
(proscribed) instead of appearing without a warning.

## Not included

- 28 inanimate nouns with genitive *-u* in the English Wiktionary where SGJP has only *-a*.
- `powinowaty` and `dzień świąteczny`, reported by mistake or not clear enough.
- Tables built on a different, unlisted mistake. New ones go into the CSV files.

The rules apply to compact packs only. Another program can call `Corrections().apply(edition,
title, pos, record)` on each decoded entry before writing it.
