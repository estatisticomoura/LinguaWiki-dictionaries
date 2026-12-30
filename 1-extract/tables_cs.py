"""Reads the inflection tables of Czech Wiktionary from the parameters of its templates.

Wiktextract reads the drawn table and leaves out every form equal to the title, so an empty
cell and a form such as the nominative look the same. The parameters say exactly what each
cell holds: {{Substantivum (cs) | snom = žena | sgen = ženy ...}}.
"""
import re

CASES = {"nom": "nominative", "gen": "genitive", "dat": "dative", "acc": "accusative",
         "voc": "vocative", "loc": "locative", "ins": "instrumental"}
NUMBERS = {"s": "singular", "p": "plural", "d": "dual"}
GENDERS = {"ma": ["masculine", "animate"], "m": ["masculine", "inanimate"], "f": ["feminine"], "n": ["neuter"]}
PARTICIPLE = {"act": ["participle", "active"], "pas": ["participle", "passive"]}
NOUN = re.compile(r"([spd]?)(nom|gen|dat|acc|voc|loc|ins)")
ADJECTIVE = re.compile(r"([sp])(nom|gen|dat|acc|voc|loc|ins)(ma|m|f|n)(-jm)?")
PERSON = re.compile(r"([sp])(pre|imp|fut)([123])")
PAST = re.compile(r"([sp])(act|pas)([mfn])")
TRANSGRESSIVE = re.compile(r"([pm])tra([mfp])")
DEGREES = {"poz": "positive", "komp": "comparative", "sup": "superlative"}
# The masculine animate column shows the inanimate form when its own parameter is absent.
SHARED = {number + case for number in "sp" for case in CASES} - {"sacc", "pnom", "pvoc"}
TEMPLATE = re.compile(r"(Substantivum|Adjektivum|Zájmeno|Číslovka|Sloveso|Stupňování)( adj)? \(cs\)")
NOTE = re.compile(r"\(([^()]*)\)")
EMPTY = {"", "-", "–", "—", "―"}


def tags_of(name, perfective):
    """Grammar of one parameter, or None when it is not a form."""
    if match := ADJECTIVE.fullmatch(name):
        number, case, gender, short = match.groups()
        return [CASES[case], NUMBERS[number], *GENDERS[gender], *(["short-form"] if short else [])]
    if match := NOUN.fullmatch(name):
        number, case = match.groups()
        return [CASES[case], *([NUMBERS[number]] if number else [])]
    if match := PERSON.fullmatch(name):
        number, tense, person = match.groups()
        mood = {"pre": ["indicative", "future" if perfective else "present"], "fut": ["indicative", "future"], "imp": ["imperative"]}
        return [["first-person", "second-person", "third-person"][int(person) - 1], NUMBERS[number], *mood[tense]]
    if match := PAST.fullmatch(name):
        number, voice, gender = match.groups()
        if number == "p":
            gender = {"m": ["masculine", "animate"], "f": ["masculine", "inanimate", "feminine"], "n": ["neuter"]}[gender]
        else:
            gender = {"m": ["masculine"], "f": ["feminine"], "n": ["neuter"]}[gender]
        return [*PARTICIPLE[voice], NUMBERS[number], *gender]
    if match := TRANSGRESSIVE.fullmatch(name):
        tense, who = match.groups()
        who = {"m": ["singular", "masculine"], "f": ["singular", "feminine", "neuter"], "p": ["plural"]}[who]
        return ["transgressive", "past" if tense == "m" else "future" if perfective else "present", *who]
    if match := re.fullmatch(r"(poz|komp|sup)[23]?", name):
        return [DEGREES[match[1]]]
    return None


def split(value):
    """Forms of one cell with their notes: "oči / (hovor.) voči" gives two."""
    for part in re.split(r"\s*/\s*|\s*<br\s*/?>\s*", value):
        notes = [note.strip(" ,") for note in NOTE.findall(part)]
        word = " ".join(NOTE.sub(" ", part).split()).strip(" ,;")
        if word not in EMPTY:
            yield word, [note for note in notes if note]


def forms(template, parameters, title):
    """[(form, tags, notes)] of one table. `parameters` maps names to plain text."""
    if not (match := TEMPLATE.fullmatch(template)):
        return []
    values = {str(name).strip(): text.strip() for name, text in parameters.items()}
    if any(text.startswith("nesklonn") for name, text in values.items() if name == "1"):
        return [(title, ["indeclinable"], [])]
    if match[1] in ("Adjektivum", "Zájmeno", "Číslovka"):
        for cell in SHARED:
            if cell + "ma" not in values and values.get(cell + "m"):
                values[cell + "ma"] = values[cell + "m"]
    perfective = values.get("dok") == "ano"
    result = []
    for name, text in values.items():
        if tags := tags_of(name, perfective):
            result += [(word, tags, notes) for word, notes in split(text)]
    return result


def unknown(template, parameters):
    """Parameters that no table shows, almost always typing mistakes, as in "sadtma"."""
    if not TEMPLATE.fullmatch(template):
        return []
    # "pre = skrýt" hides a table, and "dok = ano" marks a perfective verb.
    accepted = {"dok", "nedok", "pre", "imp", "act", "pas", "ptra", "mtra", "fut", "význam", "plurál proprií"}
    return [name for name in (str(x).strip() for x in parameters)
            if not name.isdigit() and name not in accepted and not tags_of(name, False)]


def install():
    """Makes the extractor of the Czech edition use this module."""
    from wiktextract.extractor.cs import declension, page
    from wiktextract.extractor.cs.models import Form
    from wiktextract.page import clean_node
    from wikitextprocessor import NodeKind

    def extract(wxr, word_entry, level_node, section_title):
        section = declension.DECLENSION_SECTION_TAGS.get(section_title, [])
        found = False
        for node in level_node.find_child(NodeKind.TEMPLATE):
            if not TEMPLATE.fullmatch(node.template_name):
                continue
            found = True
            clean_node(wxr, word_entry, node)
            parameters = {name: clean_node(wxr, None, value) for name, value in node.template_parameters.items()}
            for word, tags, notes in forms(node.template_name, parameters, wxr.wtp.title):
                word_entry.forms.append(Form(form=word, tags=list(dict.fromkeys(section + tags)), raw_tags=notes))
            for name in unknown(node.template_name, parameters):
                wxr.wtp.warning(f"Unknown table parameter: {name}", sortid="linguawiki_table_parameter")
        if not found:
            declension_upstream(wxr, word_entry, level_node, section_title)

    declension_upstream = declension.extract_declension_section
    page.extract_declension_section = extract
