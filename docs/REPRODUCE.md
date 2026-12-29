# Repeat the process

There are two ways. The short one proves how the published file was made from the base pack.
The long one starts from the original sources.

## Short: from the base pack

```bash
python3 -m pip install -r requirements.txt
python3 build_polish.py
```

It takes a few minutes and downloads about 350 MB. Results go to `build/polish`.

The program compares its result with the published file. **Identical** means the same bytes.
**Same content** means equal rows stored by another version of SQLite or zlib. Any other
difference is an error.

The version of `morfeusz2` matters, because it contains the SGJP dictionary. The published
pack used 1.99.16, with SGJP of 2026-11-16.

## Long: from the Wiktionary dumps

Requirements: Debian or a similar Linux, Python 3.12 or 3.13, 30 GB of free space and
preferably 16 GB of memory. It takes hours. A graphics card is optional and brings little.

```bash
# 1. Download, extract, compare with SGJP and build the pack.
#    May ask for your password to install missing Debian packages.
python3 tools/run_polish_complete.py --work ~/LinguaWiki-local --date 20261201 --sgjp-date 20261213
python3 tools/make_base_pack.py --work ~/LinguaWiki-local

# 2. Fill noun cells from SGJP, PoliMorf and reverse links.
python3 tools/supplement/polish_pipeline.py --work ~/LinguaWiki-local --downloads ~/Downloads
```

Repeat the same command after an interruption. Finished parts are kept.

Stage 2 is tied to the published base pack: it checks its hash and that of the SGJP index,
and refuses other data. Its ZIP contains `fontes.csv`, which is the file stored here as
`data/pl/supplement.csv.gz`.

### Limits of the long way

- The result published here came from this code, but the long way **has not yet been repeated
  from an empty folder** with the files in this repository.
- Wikimedia keeps dumps only for some months. After that, the exact files of 2026-12-01 must
  come from an archive. The names and hashes are in `tools/run_polish_local.py`.
- With another dump date the record numbers change. `data/pl/*.csv*` then no longer applies,
  and the constants with the expected hashes in `tools/supplement` must be updated.
- Many messages of these programs are in Portuguese.

## English and Portuguese

The first packs were converted from the ready-made files of [Kaikki](https://kaikki.org/):

```bash
python3 tools/kaikki_pipeline.py build pt --version 2026-09-26
```

The program keeps the entries of the chosen language, preserves senses, examples, IPA,
translations and forms, and checks the database. It accepts any edition listed in
`tools/kaikki_pipeline.py`. English needs about 12 GB of free space. Kaikki replaces its
files, so a new run gives newer data. The hashes of the files used in September 2026 are in
`NOTICE-DATA.md`, attached to the
[release](https://github.com/estatisticomoura/LinguaWiki-dictionaries/releases/tag/v0.6.0-prototype).

## Tests

```bash
python3 -m pip install lxml
python3 -m unittest discover -s tools/tests -t tools/tests
python3 -m unittest discover -s tools -t tools
python3 -m unittest discover -s tools/supplement -t tools/supplement
```
