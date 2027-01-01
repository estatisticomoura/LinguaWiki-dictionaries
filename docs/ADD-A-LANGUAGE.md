# Make a dictionary of another language

Polish was the first language made this way. This guide records what can be reused, what
must be written again and the method that worked, so that the next language does not start
from zero. Czech was the second one, and it needed much less: see the short way below.

## The short way

With two editions and no reference dictionary, three commands make a pack:

1. `1-extract/extract_pair.py --language CODE` downloads and reads both editions.
2. `1-extract/compare_editions.py` lists the probable mistakes. The first command already runs it.
3. `4-pack/build_pair.py EXTRACTION.zip --language CODE --out FILE` writes the pack.

`languages/CODE/language.json` describes the language for all of them. `languages/cs` is the model. The steps
below explain the decisions behind it and the longer way of Polish, which has a reference dictionary.

## What can be reused

| Part | Reuse |
|---|---|
| The four stages, their order and their checks | As they are |
| `core.py`, `build.py`, `corrections.py`, `progress_display.py`, format of the pack | As they are, or almost |
| Programs in `1-extract` without `_pl` | The method is general, but some settings are still fixed for Polish. See below |
| Programs ending in `_pl` | Write a version for the new language, using these as a model |
| `languages/pl` | Create `languages/CODE` with the same files |

### Settings still fixed for Polish

They were not turned into options because an option that nobody has tested is a promise, not a
feature. Change them together with the second language, and check that `build.py pl` still
gives an identical file.

| Where | What |
|---|---|
| `find_missing_pages.py`, `dumps_to_staging.py`, `run_all.py` | The complete Polish command. Another language uses `extract_pair.py` instead |
| `build_staging.py`, `offline_pack.py`, `block_storage.py`, `make_base_pack.py` | The pair of editions, `pl` and `en`, and the notices |
| `build_pack.py` | The letters `ąćęłńóśźż`, used to search without accents. `build_pair.py` reads them from `language.json` |

## The steps

### 1. Measure before planning

Count, in each edition, the entries, definitions, tables, empty cells and pronunciations of
the language. These numbers decide whether two editions are worth joining and how much work
the grammar needs.

### 2. Look for reference dictionaries, and read their licences first

A morphological dictionary such as SGJP saves most of the work. Apply the rule in
[SOURCES.md](SOURCES.md) before writing any code.

If there is none, the engine can learn from the complete tables of Wiktionary, with stricter
limits because it also learns their mistakes. A large collection of texts could then confirm
that a proposed form is used. This has not been tried here. Texts do not tell the case of a
form, and a rare word may be missing without being wrong.

### 3. Extract, and freeze the result

Write `languages/CODE/language.json`. It has the code and the English name of the language, the
heading that opens it in each edition, and the date of the Wiktionary files. Then run:

```bash
python3 1-extract/extract_pair.py --language CODE
```

It downloads both editions, reads them, compares their tables and writes one ZIP file with the
records, the problems found and the first lists of probable mistakes. It needs Python 3.12 or
newer, about 20 GB of disk and some hours. After an interruption the same command goes on.
A bar shows each step, and `--watch` shows it in another terminal.

Look at real entries before trusting the extractor. In Czech it left out every form equal to the
title, so an empty cell and a nominative looked the same. `tables_cs.py` reads the parameters of
the templates instead. `tables` in `language.json` names such a module.

Publish the base pack with its hash. Every later stage starts from that file, so mistakes can
be compared and the slow stage is not repeated.

### 4. Describe the grammar

Write `nouns_CODE.py` and `read_nouns_CODE.py` in `3-inflect`. They must define:

1. the cells of a complete table, and how the labels of the source map to them;
2. access to the reference dictionary, if there is one;
3. what changes the inflection, such as gender, animacy or declension;
4. the limits for accepting an analogy, chosen on the development half;
5. exceptions, each one justified by a measured failure.

`propose_forms.py` uses from the first file `Nouns`, `SLOTS`, `NOT_STANDARD`, `paradigms`,
`noun_class` and `plural_note`, and from the second `nouns` and `add_supplement`.

Languages without cases need fewer cells, not another method. For languages with little
inflection, stages 2 and 3 may not be needed.

### 5. Fill the gaps in order of confidence

Without a reference dictionary, the two editions can check each other, because they are written by
different people. `compare_editions.py` does it: when they disagree, the inflection learnt from the
words that are equal in both decides.


1. A reference dictionary that agrees with every known form.
2. The other edition, or pages of inflected forms that point to the word.
3. Rules without exceptions.
4. Analogy with words of the same ending.
5. Nothing. Leave the gap.

### 6. Measure, then correct

Hide complete tables, rebuild them and count the differences. Read the differences: many are
mistakes of the source. Put the certain ones in `fixes.csv` and
keep the doubtful ones out.

### 7. Look at the recent edits

`extract_pair.py` also writes `lists/recent-edits-EDITION.csv`: the entries whose last edit before the
dump was undone later, or was anonymous and recent. Look at all of them, the undone ones first. The
`.jsonl` file has the text before the edit, in the dump and now. Correct in `languages/CODE` what was
spoiled. **Do it again whenever a dictionary is made from newer dumps.** For Polish, which has its own
commands, run `python3 1-extract/recent_edits.py --language pl --date DATE`.

### 8. Report the mistakes, at the end

Tell the editors of Wiktionary only when the list has stopped changing. Each source compared and each second opinion
removes doubtful cases, and a mature list gives less work to the people who check it. One message, with the clearest
cases first, is better than several. A form that is plainly wrong can be reported at once.

### 9. Prove it

Add the published hash to `languages/CODE/pack.json`. `build.py CODE` must give the same file
in an empty folder.

## What Polish taught

These rules came from mistakes found during the work. They probably apply to other languages.

- **One disagreement is enough to reject a paradigm.** Words spelled alike can inflect
  differently, and a paradigm that contradicts one known form belongs to another word.
- **If the gender is not known, do not guess it.** Most wrong tables started there.
- **Homographs of one edition must agree** when the reader sees them in one table.
- **"No plural" must come from the source.** A missing plural is a gap, not a fact.
- **Do not invent a plural** that the source does not show. Only the reference may add it.
- **In an expression, first find the word that rules it.** The others follow it or stay still.
- **Regional and old forms do not teach the standard ones.**
- **Accepted variants are not mistakes.** They get their own file and their own mark.
- **A correction names the exact wrong form,** so it stops by itself when the source changes.
- **Every generated form carries a mark** that the reader can see.
- **Words with the same ending stay on the same side** when dividing data for measurement.
  Otherwise the engine is tested on what it has just learnt.

## Files of a language

| File in `languages/CODE` | Content |
|---|---|
| `README.md` | What is special about the language and the sources |
| `pack.json` | Addresses and hashes of the base pack, published pack and word list |
| `supplement.csv.gz` | Result of stage 2 |
| `plural.csv` | Nouns checked for the note "no plural" |
| `fixes.csv` | Mistakes of the source and their corrections |
| `second-forms.csv` | Accepted variants missing from the source |
