# Repeat the process

There are two ways. The short one proves how the published file was made from the base pack.
The long one starts from the original sources.

## Short: from the base pack

```bash
python3 -m pip install -r requirements.txt
python3 build.py pl
```

It takes a few minutes and downloads about 350 MB. Results go to `build/pl`.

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
python3 1-extract/run_all.py --work ~/LinguaWiki-local --date 20261201 --sgjp-date 20261213
python3 1-extract/make_base_pack.py --work ~/LinguaWiki-local

#    List the entries that may have been spoiled just before the dump, and look at them.
python3 1-extract/recent_edits.py --work ~/LinguaWiki-local --language pl --date 20261201

# 2. Fill noun cells from SGJP, PoliMorf and reverse links.
python3 2-supplement/run_supplement.py --work ~/LinguaWiki-local --downloads ~/Downloads
```

Repeat the same command after an interruption. Finished parts are kept.

Stage 2 is tied to the published base pack: it checks its hash and that of the SGJP index,
and refuses other data. Its ZIP contains `fontes.csv`, which is the file stored here as
`languages/pl/supplement.csv.gz`.

### Limits of the long way

- The result published here came from this code, but the long way **has not yet been repeated
  from an empty folder** with the files in this repository.
- Wikimedia keeps dumps only for some months. After that, the exact files of 2026-12-01 must
  come from an archive. The names and hashes are in `1-extract/download_and_extract.py`.
- With another dump date the record numbers change. the CSV files in `languages/pl` then no longer apply,
  and the constants with the expected hashes in `2-supplement` must be updated.
- Many messages of these programs are in Portuguese.

## English and Portuguese (old method)

**Do not use this for a new language.** These two packs came before the process described here, and
they will be made again with it. This section remains while they are still offered, so that their
origin is known. For a new language, see [ADD-A-LANGUAGE.md](ADD-A-LANGUAGE.md).

They were converted from the ready-made files of [Kaikki](https://kaikki.org/), and not from the
original files of Wiktionary:

```bash
python3 1-extract/build_from_kaikki.py build pt --version 2026-09-26
```

The program keeps the entries of the chosen language, preserves senses, examples, IPA,
translations and forms, and checks the database. It accepts any edition listed in
`1-extract/build_from_kaikki.py`. English needs about 12 GB of free space. Kaikki replaces its
files, so a new run gives newer data. The hashes of the files used in September 2026 are in
`NOTICE-DATA.md`, attached to the
[release](https://github.com/estatisticomoura/LinguaWiki-dictionaries/releases/tag/v0.6.0-prototype).

## Tests

```bash
python3 -m pip install lxml
for folder in 1-extract/tests 2-supplement 3-inflect 4-pack; do
  python3 -m unittest discover -s $folder -t $folder
done
```
