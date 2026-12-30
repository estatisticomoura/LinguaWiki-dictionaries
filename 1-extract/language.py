"""What each language needs to be extracted, read from languages/CODE/language.json.

    code       ISO code of the language
    name       its name in English
    sections   heading that opens the language in each edition, as a regular expression
    form_pages optional, for editions with a page for each inflected form. Such a page is kept as text and not
               read: every definition matches "definition" and nothing matches "entry"
    tables     optional module of this folder that reads the tables of one edition
    letters    letters with a sign, and in "simple" what each one becomes in a search without accents
    grammar    beginnings of the words that name a case, a number or a person in the definitions
    forms      definitions that only say of which word this is a form, as a regular expression for each edition
    usage      notes of the forms and the label that the app knows for them
    dumps      date of the Wiktionary files, so that everybody starts from the same ones
"""
import json
from pathlib import Path
import re

LANGUAGES = Path(__file__).resolve().parents[1] / "languages"


def load(code):
    path = LANGUAGES / code / "language.json"
    if not path.is_file():
        raise ValueError(f"Missing {path}. See docs/ADD-A-LANGUAGE.md")
    settings = json.loads(path.read_text(encoding="utf-8"))
    if settings["code"] != code:
        raise ValueError(f"Wrong code in {path}")
    return settings


def has_section(code, edition, text, _patterns={}):
    """Whether a page of an edition has an entry in this language."""
    key = code, edition
    if key not in _patterns:
        # A page saved on Windows ends its lines with \r.
        _patterns[key] = re.compile(load(code)["sections"][edition].removesuffix("$") + r"\r?$", re.M | re.I)
    return bool(_patterns[key].search(text))


def form_page(code, edition, text, _patterns={}):
    """The section of this language, if it only says of which words the title is a form. Otherwise None."""
    key = code, edition
    if key not in _patterns:
        settings = load(code)
        rules = settings.get("form_pages", {}).get(edition)
        _patterns[key] = rules and [re.compile(settings["sections"][edition].removesuffix("$") + r"\r?$", re.M | re.I),
                                    re.compile(rules["definition"]), re.compile(rules["entry"])]
    if not _patterns[key]:
        return None
    heading, definition, entry = _patterns[key]
    if not (start := heading.search(text)):
        return None
    following = re.compile(r"^==[^=]", re.M).search(text, start.end())
    section = text[start.end():following.start() if following else None].replace("\r", "").strip()
    lines = [line for line in section.split("\n") if re.match(r"#+[^#:*]", line)]
    if not lines or entry.search(section) or not all(definition.match(line) for line in lines):
        return None
    return section
