# Make a dictionary of another language

Polish was the first language made this way. This guide records what can be reused, what
must be written again and the method that worked, so that the next language does not start
from zero. It will be revised after the second one.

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
| `filter_xml.py`, `find_missing_pages.py` | Name of the language section in each edition |
| `run_wiktextract.py`, `extract_shards.py` | `--language-code pl` and the edition |
| `download_and_extract.py` | Names, sizes and hashes of the dumps, and the reference dictionary |
| `build_staging.py`, `offline_pack.py`, `block_storage.py`, `make_base_pack.py` | The pair of editions, `pl` and `en`, and the notices |
| `build_pack.py`, `read_pack.py` | The letters `ąćęłńóśźż`, used to search without accents |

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

1. A reference dictionary that agrees with every known form.
2. The other edition, or pages of inflected forms that point to the word.
3. Rules without exceptions.
4. Analogy with words of the same ending.
5. Nothing. Leave the gap.

### 6. Measure, then correct

Hide complete tables, rebuild them and count the differences. Read the differences: many are
mistakes of the source. Put the certain ones in `fixes.csv`, report them to Wiktionary, and
keep the doubtful ones out.

### 7. Prove it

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
