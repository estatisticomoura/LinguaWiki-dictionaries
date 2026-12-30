# Sources, licences and permissions

## What is used

| Source | Version | Used for | Licence |
|---|---|---|---|
| [Polish Wiktionary](https://pl.wiktionary.org/) | Dump of 2026-12-01 | Articles in Polish | CC BY-SA 4.0 |
| [English Wiktionary](https://en.wiktionary.org/) | Dump of 2026-12-01 | Articles in English | CC BY-SA 4.0 |
| [SGJP](https://morfeusz.sgjp.pl/) | 2026-12-13 (stages 1 and 2), 2026-11-16 (stage 3) | Inflected forms, checking | BSD-2-Clause |
| [PoliMorf](https://morfeusz.sgjp.pl/) | 2025-02-16 and 2026-12-13 | Inflected forms, checking | BSD-2-Clause |
| [dictionary-pl](https://www.npmjs.com/package/dictionary-pl) | 2.0.0 | List of words that helps the engine learn endings | GPL, LGPL or MPL |

`dictionary-pl` is not copied here or into the dictionary. The program downloads it and uses
only its headwords. Every form learnt from them comes from SGJP.

Wiktextract, Wikitextprocessor and Scribunto are downloaded at fixed revisions by
`1-extract/download_and_extract.py`. They are programs, not data in the dictionary.

## Rule for new sources

The dictionary derives from Wiktionary, so it must be CC BY-SA 4.0, and that licence does not
allow extra restrictions. A new source therefore falls into one of these cases:

| The source allows | What LinguaWiki does |
|---|---|
| Distribution under CC BY-SA 4.0, by its licence or by written permission | Includes the data and gives credit |
| Comparison only | Publishes the code and the list of probable mistakes, not the data |
| Non-commercial use, or use by LinguaWiki alone | Does not mix it with the dictionary |

Original files of other projects are not stored here unless their licence allows it. The
documentation says where to get them, and each person must follow their terms.

## Permissions received

**LEMLAT 3.0**, for the Latin dictionary. On 30 December 2026 Professor Marco Passarotti, of the CIRCSE
Research Centre, allowed its use by e-mail to analyse the Latin forms of Wiktionary, publish a list of probable mistakes, and check and
complete the tables, distributed under CC BY-SA 4.0. So far it was only used
to check the forms: nothing from LEMLAT is in the dictionary. To cite:
[Passarotti et al. (2017)](https://aclanthology.org/W17-0506.pdf).

Every source in the published dictionaries is used under its public licence.

When an author gives permission, this section will record who gave it, the date, what it
covers and the credit requested. Private messages are published only if the author agrees.
