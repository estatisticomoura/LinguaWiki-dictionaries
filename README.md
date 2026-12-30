# LinguaWiki dictionaries

Free offline dictionaries built from Wiktionary, with everything needed to understand,
check and repeat how they were made. They are used by the LinguaWiki app for Android, but
each one is an ordinary SQLite file that any program can read.

*Resumo em português: [docs/RESUMO.pt.md](docs/RESUMO.pt.md).*

LinguaWiki is an independent project by Caio Moura Quina. The Wikimedia Foundation does
not operate or endorse it.

## Dictionaries

| Dictionary | Definitions in | Download | Made by |
|---|---|---|---|
| Polish | Polish and English | [pl-hybrid-3445b634be24efa9](https://github.com/estatisticomoura/LinguaWiki-dictionaries/releases/tag/pl-hybrid-3445b634be24efa9) | The process described here |
| Czech | Czech and English | [cs-hybrid-53bceef32df31e01](https://github.com/estatisticomoura/LinguaWiki-dictionaries/releases/tag/cs-hybrid-53bceef32df31e01) | [Its own shorter process](languages/cs/README.md) |
| Latin | English, from Wiktionary and from Lewis and Short | [la-hybrid-5f1cf8cbe3a39b82](https://github.com/estatisticomoura/LinguaWiki-dictionaries/releases/tag/la-hybrid-5f1cf8cbe3a39b82) | [Its own shorter process](languages/la/README.md) |
| English, Portuguese | The same language | [v0.6.0-prototype](https://github.com/estatisticomoura/LinguaWiki-dictionaries/releases/tag/v0.6.0-prototype) | [A simpler conversion](docs/REPRODUCE.md#english-and-portuguese) |

These are prototypes. Read [what was measured and what was not](docs/QUALITY.md) before
relying on them.

## Rebuild the Polish dictionary

You need Linux, Python 3.11 or newer and about 2 GB of free space.

```bash
git clone https://github.com/estatisticomoura/LinguaWiki-dictionaries.git
cd LinguaWiki-dictionaries
python3 -m venv .venv && . .venv/bin/activate
python3 -m pip install -r requirements.txt
python3 build.py pl
```

The last line of the output says whether your file is identical to the published one. This
starts from a frozen base pack. To start from the original Wiktionary files, see
[REPRODUCE.md](docs/REPRODUCE.md).

## Folders

| Folder | Content |
|---|---|
| `1-extract` | From the Wiktionary files to a base pack |
| `2-supplement` | Missing forms that a source confirms |
| `3-inflect` | Missing forms from rules and analogy |
| `4-pack` | Corrections and the final file |
| `languages/pl`, `languages/cs`, `languages/la` | Everything that belongs to one dictionary: versions, hashes, corrections, data |

Programs are named after what they do. A name ending in `_pl` has rules of the Polish
language inside.

## Documentation

| Document | Question it answers |
|---|---|
| [HOW-IT-WORKS.md](docs/HOW-IT-WORKS.md) | What happens to the data, and why was it done this way? |
| [REPRODUCE.md](docs/REPRODUCE.md) | How do I repeat each step? |
| [PROGRAMS.md](docs/PROGRAMS.md) | What does each program do, and in which order? |
| [ADD-A-LANGUAGE.md](docs/ADD-A-LANGUAGE.md) | How do I make a dictionary of another language? |
| [SOURCES.md](docs/SOURCES.md) | Where does the data come from, and what may I do with it? |
| [QUALITY.md](docs/QUALITY.md) | How good is it, and where does it fail? |
| [INFLECTION.md](docs/INFLECTION.md) | How are missing forms found? |
| [CORRECTIONS.md](docs/CORRECTIONS.md) | Which source mistakes are corrected? |
| [PACK-FORMAT.md](docs/PACK-FORMAT.md) | How do I read the file in my own program? See also [read_pack.py](read_pack.py). |

## Licences

- **Dictionaries, data files and documentation:** [CC BY-SA 4.0](LICENSE-DATA.md), because
  they derive from Wiktionary. You may use and change them, also commercially, if you give
  credit and keep the same licence.
- **Program code:** [MIT](LICENSE).
- **SGJP and PoliMorf data:** BSD-2-Clause. Keep the notices in [NOTICE.md](NOTICE.md).

## Mistakes and contributions

A wrong definition usually comes from Wiktionary, and the best place to fix it is there.
For a wrong inflected form or a problem in the process, open an issue here with the word,
the form and, if possible, a source.

The code was written with the help of AI tools, under the direction of the author, who
decided the rules and tested the results.
