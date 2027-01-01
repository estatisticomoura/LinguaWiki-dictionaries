# Programs, in the order they run

Only the programs in **bold** are run by hand. The others are called by them. A name ending
in `_pl` contains rules of the Polish language.

## 1-extract

**`run_all.py`** runs these steps and writes one report:

| Step | Program | What it does |
|---|---|---|
| 1 | `download_and_extract.py` | Downloads the dumps and SGJP, checks the hashes, installs fixed versions of the extractor and starts `dumps_to_staging.py` |
| 2 | `export_report.py` | Collects a small sample for review |
| 3 | `run_link_paradigms.py` | Builds the SGJP index and links each Polish entry to its paradigm |
| 4 | `run_top500.py` | Looks up the 500 most frequent words and lists the ones that fail |
| 5 | `run_pronunciation_check.py` | Counts the entries that have a pronunciation |
| 6 | `run_block_storage.py` | Writes the offline pack, compresses it and compares every record |

**`make_base_pack.py`** then adds the notices and writes the base pack.

`dumps_to_staging.py` calls:

| Program | What it does |
|---|---|
| `stage_xml.py`, `filter_xml.py`, `merge_xml.py` | Keep only the pages with a Polish section and the templates they need |
| `extract_shards.py`, `run_wiktextract.py` | Run Wiktextract in parts that can be resumed |
| `demonstratives_pl.py` | Reads one Polish table that the extractor does not know |
| `find_missing_pages.py`, `recover_pages.py`, `recover_pages_from_parts.py`, `repair_english_source.py` | Find pages that an entry includes but the filter left out, and bring them back |
| `shards_to_staging.py`, `collect_shards.py`, `retry_empty_pages.py` | Join the parts and try the empty pages again |
| `headword_forms_pl.py`, `headword_clauses_pl.py` | Read forms written in sentences, such as "genitive singular of" |
| `compare_forms_pl.py`, `recheck_forms_pl.py`, `sgjp_match_pl.py`, `sgjp_index_pl.py`, `run_sgjp_index.py`, `sgjp_coverage_pl.py`, `link_paradigms_pl.py` | Compare every form with SGJP |
| `build_staging.py`, `check_staging.py` | Write one database with both editions and test it |

Shared parts:

| Program | What it does |
|---|---|
| `offline_pack.py`, `run_offline_pack.py`, `block_storage.py` | Format of the base pack |
| `read_entry_pl.py`, `run_top100.py`, `query_samples.py`, `quality_gate.py` | Checks |
| `verbs_pl.py`, `declension_pl.py`, `normalize_forms_pl.py`, `confirm_forms_pl.py`, `evaluate_forms_pl.py`, `check_forms_pl.py`, `sample_xml_pl.py` | Grammar labels, tests and shared functions. Their full enrichment of a single edition was an earlier method; the current process uses only parts of it |
| `language.py` | Reads the settings of a language |
| **`progress_bar.py`** | One fixed line with bar, count and time left. Every new program that takes more than a minute uses it |
| `progress_display.py` | The progress shown on the screen |
| **`build_from_kaikki.py`**, `build_single_pack.py` | Old method, only for the current English and Portuguese packs. Not for new languages |

For any other language:

| Program | What it does |
|---|---|
| **`extract_pair.py`** | Downloads and reads both editions of a language and writes one ZIP file |
| **`recent_edits.py`** | Lists the entries that may have been vandalised just before the dump. `extract_pair.py` runs it. For Polish it is run by hand |
| `compare_editions.py` | Lists the forms that are probably wrong in each edition |
| `tables_cs.py` | Reads the tables of Czech Wiktionary |

Some messages and checkpoints mention other stage numbers. They come from the development of
this folder and are not the four stages of the process.

## 2-supplement

**`run_supplement.py`** runs:

| Program | What it does |
|---|---|
| `review_variants_pl.py`, `export_evidence_pl.py` | Collect SGJP paradigms for the incomplete nouns |
| `audit_nouns_pl.py`, `empty_nouns_pl.py` | Count which cells each noun has |
| `build_supplement_pl.py` | Accepts a form only if everything already known agrees |
| `noun_families_pl.py` | Learns endings from complete nouns of the same kind |
| `reference_sgjp_pl.py`, `reference_polimorf_pl.py` | Read the two reference dictionaries |
| `classify_gaps.py` | Explains what is still missing |

## 3-inflect

| Program | What it does |
|---|---|
| **`propose_forms.py`** | Measures the engine and writes the proposed forms |
| `core.py` | Learning by ending, measurement and conflicts, for any language |
| `nouns_pl.py` | Grammar of Polish nouns and access to SGJP |
| `read_nouns_pl.py` | Reads the nouns from the base pack |

## 4-pack

| Program | What it does |
|---|---|
| **`build_pack.py`** | Writes the final dictionary |
| `build_pair.py` | Writes the dictionary of a language from the extraction of its two editions, in one step |
| `build_latin.py` | Writes the Latin dictionary from English Wiktionary and Lewis and Short |
| **`corrections.py`** | Applies `fixes.csv` and `second-forms.csv` |

## Speed

- Long work is divided among processes. The number follows the threads of the processor and the free
  memory, about 1.25 GB for each process. `--workers` changes it.
- A graphics card does not help here. Reading pages, running their Lua modules, decompressing and writing
  to SQLite are long chains of different decisions, and a card is fast at repeating one calculation.
- It may help a future program that trains or runs a neural network, such as one for pronunciation. That program
  must time a sample on the processor and on the card, use the faster one, and work without a card.

## In the main folder

| Program | What it does |
|---|---|
| **`build.py`** | Runs stages 3 and 4 and compares the result with the published file |
| **`read_pack.py`** | Looks up a word |
