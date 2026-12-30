"""Strict adapter for the expanded six-column Polish demonstrative table."""
import re

CASES = {"mianownik": "nominative", "dopełniacz": "genitive", "celownik": "dative",
         "biernik": "accusative", "narzędnik": "instrumental", "miejscownik": "locative",
         "wołacz": "vocative"}
COLUMNS = ("mos/mzw", "mrz", "ż", "n", "mos", "nmos")
SLOTS = (("singular", "masculine", "animate"), ("singular", "masculine", "inanimate"),
         ("singular", "feminine"), ("singular", "neuter"), ("plural", "virile"),
         ("plural", "nonvirile"))


def variants(text):
    """Separate only the observed explicit colloquial variant marker."""
    output = []
    for part in text.split(" / "):
        part = part.strip()
        qualifier = []
        if part.startswith("pot. "):
            part = part.removeprefix("pot. ")
            qualifier = ["colloquial"]
        if not re.fullmatch(r"[a-ząćęłńóśźż]+", part):
            raise ValueError(f"Unsupported demonstrative surface/qualifier: {text}")
        output.append((part, qualifier))
    return output


def parse_rows(number_header, gender_header, rows):
    if number_header != [("przypadek", 1), ("liczba pojedyncza", 4), ("liczba mnoga", 2)]:
        raise ValueError("Unexpected demonstrative number header")
    if tuple(gender_header) != COLUMNS:
        raise ValueError("Unexpected demonstrative gender header")
    found = set()
    out = []
    for label, cells in rows:
        if label not in CASES or label in found:
            raise ValueError("Unexpected or duplicate case row")
        found.add(label)
        column = 0
        for surface, span in cells:
            if span < 1 or column + span > len(SLOTS):
                raise ValueError("Invalid demonstrative cell span")
            for part, qualifier in variants(surface):
                for slot in SLOTS[column:column + span]:
                    out.append({"form": part, "tags": [CASES[label], *slot, *qualifier]})
            column += span
        if column != len(SLOTS):
            raise ValueError("Incomplete demonstrative case row")
    if found != set(CASES):
        raise ValueError("Incomplete demonstrative table")
    return out


def extract(wxr, node, sense_index):
    from wiktextract.page import clean_node
    from wiktextract.extractor.pl.models import Form
    expanded = wxr.wtp.parse(wxr.wtp.node_to_wikitext(node), expand_all=True)
    tables = list(expanded.find_html_recursively("table"))
    if len(tables) != 1:
        raise ValueError("Expected one demonstrative table")
    trs = list(tables[0].find_html("tr"))
    if len(trs) != 9:
        raise ValueError("Unexpected demonstrative row count")
    def value(n):
        return clean_node(wxr, None, n)
    def cell(n):
        if int(n.attrs.get("rowspan", "1")) != 1:
            raise ValueError("Unexpected rowspan in demonstrative body")
        return value(n), int(n.attrs.get("colspan", "1"))
    number = [(value(n), int(n.attrs.get("colspan", "1"))) for n in trs[0].find_html("th")]
    genders = list(trs[1].find_html("td"))
    if any(n.attrs.get("class") != "forma" or cell(n)[1] != 1 for n in genders):
        raise ValueError("Unexpected demonstrative gender row")
    rows = []
    for tr in trs[2:]:
        tds = list(tr.find_html("td"))
        if not tds or tds[0].attrs.get("class") != "forma" or any(
                n.attrs.get("class") == "forma" for n in tds[1:]):
            raise ValueError("Unexpected demonstrative case row")
        rows.append((value(tds[0]), [cell(n) for n in tds[1:]]))
    return [Form(**row, sense_index=sense_index) for row in parse_rows(
        number, [value(n) for n in genders], rows)]
