# How the Polish dictionary is made

## The idea

Polish Wiktionary explains Polish words in Polish. English Wiktionary explains them in
English. Each has words, forms and pronunciations that the other lacks. LinguaWiki puts
both in one file, **without merging their articles**: the reader always knows which edition
says what.

Polish words change a lot. A noun can have fourteen forms, and many Wiktionary articles
show none or only some of them. The second goal is therefore to complete the tables, and to
say clearly when a form was not taken from a source.

## The four stages

```text
Wiktionary dumps + SGJP
   │  1. Extract   tools/run_polish_complete.py, tools/make_base_pack.py
   ▼
Base pack
   │  2. Supplement   tools/supplement/polish_pipeline.py
   ▼
data/pl/supplement.csv.gz
   │  3. Inflect   tools/inflection/run.py
   ▼
Proposed forms
   │  4. Correct and pack   tools/build_compact_pack.py
   ▼
Published dictionary
```

`build_polish.py` runs stages 3 and 4 from frozen results of stages 1 and 2.

### 1. Extract

The program downloads the official dumps of both editions, checks their published hashes and
runs [Wiktextract](https://github.com/tatuylonen/wiktextract) at a fixed revision. It keeps
the Polish sections, then compares their forms with SGJP, the Grammatical Dictionary of
Polish. The result has 1,583,912 records from both editions, most of them pages for inflected
forms. 163,236 titles have a definition.

### 2. Supplement

This stage fills noun cells that are empty in the article. A form is accepted only from:

- a paradigm of SGJP or PoliMorf that agrees with every form already in the article;
- the table of the same noun in the other edition, if other pages confirm it;
- links in the opposite direction, from the page of an inflected form to its headword;
- a few rules, such as the vocative of verbal nouns.

If two sources disagree, the cell stays empty. The column `origem` of the file records where
each form came from.

### 3. Inflect

The [inflection engine](INFLECTION.md) deals with the nouns that are still incomplete. It
tries SGJP again with fewer known forms, then looks at how words with the same ending
behave. It predicts only when enough of them agree. Forms from rules or analogy get an
**asterisk** in the app.

### 4. Correct and pack

Known mistakes of the source tables are [corrected](CORRECTIONS.md), accepted variants are
added with a **dagger**, and everything is written in a [compact format](PACK-FORMAT.md).

## Decisions and reasons

| Decision | Reason |
|---|---|
| Keep the two editions separate | Their articles disagree in structure and content. Merging them would create statements that nobody wrote. |
| Read the dumps instead of a ready-made extraction | The date, the extractor and the settings are known, so the result can be repeated. |
| Prefer a gap to a guess | A wrong form with no warning is worse than a missing one. |
| Mark generated forms | The reader can decide how much to trust them. |
| Correct mistakes with a visible list | Each correction names the exact wrong form. If Wiktionary changes, the rule stops acting. |
| Report mistakes to Wiktionary | The correction then helps everyone, not only users of this app. |
| Use only sources that allow redistribution | See [SOURCES.md](SOURCES.md). |
| Freeze the results of the slow stages | Extraction takes hours, and old dumps disappear from the servers. |

## What does not change

Definitions, examples, translations, etymologies and pronunciations are copied as they are in
Wiktionary. No text is written or rewritten by a language model.
