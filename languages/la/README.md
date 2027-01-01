# Latin

The pack of 31 December 2026 has 238 corrections. It has 85,904 titles, 94,365 definitions of Wiktionary, 51,645 articles of
Lewis and Short and 1,961,192 inflected forms, in 40 MB.

## Sources

| Source | Use | Licence |
|---|---|---|
| English Wiktionary, dump of 1 December 2026 | Definitions, examples, pronunciations and tables | CC BY-SA 4.0 |
| [Lewis and Short, *A Latin Dictionary*](https://github.com/PerseusDL/lexica) (1879), Perseus Digital Library | Its whole text, as a second dictionary | CC BY-SA 4.0 |
| [Gaffiot](https://github.com/Gaffiot/digital-gaffiot-json), digital edition of 2016 | Only checks genders, declensions and long vowels. Nothing from it is in the pack | CC BY-NC-ND 4.0 |
| *Dicionário de Latim-Português*, Porto Editora, 2nd edition, 2001 | Only checks doubtful long vowels. Nothing from it is in the pack | All rights reserved |
| *Cassell's Latin Dictionary*, 1897 | Only checks doubtful long vowels. Nothing from it is in the pack | Public domain |
| [LEMLAT 3.0](https://github.com/CIRCSE/LEMLAT3) | Only checks the forms. Nothing from it is in the pack | CC BY-NC-SA 4.0, with permission of its author. See [SOURCES.md](../../docs/SOURCES.md) |

The Latin edition of Wiktionary has few entries that are not inflected forms, so it is not used.

## What is special

- The two works are never mixed. 21,490 titles are only in Lewis and Short.
- English Wiktionary has more than 800,000 pages that only say of which word the title is a form. They are not read as
  entries. Their text is kept in `en-forms.jsonl.gz`, to check the tables and to find 35,531 contracted forms, such as
  *amasset* for *amavisset*, that few tables show.
- Titles have no long vowels. The field `head` has them.
- Lewis and Short writes *Juno* and Wiktionary *Iuno*. The article goes under the title of Wiktionary.
- `fixes.csv` has the corrections. A row stops acting when Wiktionary no longer has the mistake, and the program names it.
- The extractor takes the last line of a quotation for a transcription in Latin letters, as if the word were Greek. The program puts
  it back in 1,743 quotations. In the older ones, the line before it is only the name of the author, and the quotation replaces it.
- Lewis and Short also mark some vowels that are only long by position. Wiktionary marks those long by nature. An editor of
  Wiktionary showed it with *zaplūtus*, from Greek ζᾰ-, and the same holds for *scazōn*. Both corrections were withdrawn.
- LEMLAT does not mark long vowels, so it cannot check them. See [QUALITY.md](../../docs/QUALITY.md).

## Repeat the pack

```bash
python3 1-extract/extract_pair.py --language la
git clone --depth 1 https://github.com/PerseusDL/lexica
python3 4-pack/build_latin.py LinguaWiki-la-extraction.zip \
  --lewis-short lexica/CTS_XML_TEI/perseus/pdllex/lat/ls/lat.ls.perseus-eng2.xml --out la.sqlite
python3 read_pack.py la.sqlite amo
```

The last step takes about a minute.
