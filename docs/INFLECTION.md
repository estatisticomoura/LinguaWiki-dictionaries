# Inflection engine

`3-inflect` fills missing inflected forms and lists source forms that look
wrong. It writes proposals to CSV files and never changes the pack.

## Method

1. **Reference first.** Use a paradigm from a reference dictionary when exactly
   one fits the headword, gender and every form already known.
2. **Rules and analogy second.** For words outside the reference, learn how words
   with the same ending and class inflect. Predict only when enough of them agree.
3. **Measure before publishing.** Hide complete source tables, predict them and
   compare. Limits are tuned on one half of the words; the reserved half is only
   for the final measurement. Words sharing an ending stay in the same half.
4. **Stay silent when unsure.** Conflicts, dialect words and unknown genders keep
   their gaps. A plural that the source does not show is never invented; only the
   reference dictionary may add it.
5. **Homographs must agree.** The app shows homographs of one edition in one table,
   so a proposal that contradicts another entry of the same spelling is dropped.
6. **Mark what was generated.** `asterisk=1` identifies forms built by rule or
   analogy.

## Files

| File | Role |
|---|---|
| `core.py` | Learning, measuring, conflict checks and suspect forms. No language in it. |
| `nouns_pl.py` | Polish slots, SGJP access, genders, limits and special rules. |
| `read_nouns_pl.py` | Reads noun entries from a LinguaWiki pack. |
| `propose_forms.py` | Command line. `--language` chooses the two files above. |

## Run

```bash
pip install -r requirements.txt
python3 3-inflect/propose_forms.py --pack PACK.sqlite --supplement supplement.csv --words WORDS.txt --out OUTPUT_FOLDER
python3 -m unittest discover -s 3-inflect -t 3-inflect
```

`supplement.csv` is `languages/pl/supplement.csv.gz`, uncompressed. `--words` accepts an
optional word list that enlarges the training set; inflected forms still come
only from SGJP. A full run takes about one minute.

Outputs: `cells.csv` (proposed forms), `records.csv` (status and plural note of each incomplete
entry), `suspects.csv` (source forms to review) and `report.json` (measurements).

The measurements are in [QUALITY.md](QUALITY.md).

`4-pack/build_pack.py` puts `cells.csv` and the plural notes of `records.csv` into the pack.
For another language, see [ADD-A-LANGUAGE.md](ADD-A-LANGUAGE.md).

## Not done yet

- Verbs, adjectives, pronouns and numerals.
