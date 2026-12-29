#!/usr/bin/env python3
"""Reproducible, morphology-stratified XML sample for local Wiktextract.
Keep all non-main namespaces, so template/module/appendix dependencies survive.
A sample is not a production dump: main-namespace dependencies can be absent.
"""
import argparse
import bz2
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET

from check_polish_reference import REFERENCE, STAGE4_REFERENCE, STAGE5_REFERENCE

HEAD = re.compile(r"(?m)^==(?!=).*?==[ \t]*$")
POLISH = re.compile(r"\{\{język polski\}\}")
DECL = re.compile(r"(?m)^\{\{odmiana\}\}(.*?)(?=^\{\{(?:przykłady|składnia|kolokacje|synonimy|antonimy|hiperonimy|hiponimy|holonimy|meronimy|pokrewne|frazeologia|etymologia|uwagi|tłumaczenia|źródła)\}\}|\Z)", re.S | re.M)
TEMPLATE = re.compile(r"\{\{\s*(odmiana-[^|}\n]+)")
STRATA = ("verb", "noun", "adjective", "other-declension", "without-template")
ANCHORS = {row[1] for row in REFERENCE + STAGE4_REFERENCE + STAGE5_REFERENCE}


def polish_section(text):
    heads = list(HEAD.finditer(text))
    for i, head in enumerate(heads):
        if POLISH.search(head.group()):
            return text[head.end():heads[i+1].start() if i+1 < len(heads) else len(text)]
    return None


def stratum(section):
    match = DECL.search(section)
    names = TEMPLATE.findall(match.group(1)) if match else []
    for part, key in (("czasownik", "verb"), ("rzeczownik", "noun"), ("przymiotnik", "adjective")):
        if any(part in n for n in names):
            return key
    return "other-declension" if names else "without-template"


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def sample(source, destination, per_stratum=20):
    if per_stratum < 1 or source.resolve() == destination.resolve():
        raise ValueError("sample size must be positive and output must differ from input")
    groups = {key: [] for key in STRATA}
    counts = Counter()
    fixed = {}
    nonmain = Counter()
    with bz2.open(source, "rb") as stream, bz2.open(destination, "wb") as out:
        out.write(b'<?xml version="1.0" encoding="UTF-8"?><mediawiki>\n')
        parser = ET.iterparse(stream, events=("start", "end"))
        _, root = next(parser)
        for event, page in parser:
            if event != "end" or page.tag.rsplit("}", 1)[-1] != "page":
                continue
            title = page.findtext("{*}title")
            ns = page.findtext("{*}ns")
            if ns != "0":
                out.write(ET.tostring(page, encoding="utf-8"))
                nonmain[ns] += 1
            else:
                counts["main_pages"] += 1
                section = polish_section(page.findtext("{*}revision/{*}text") or "")
                if section is not None:
                    group = stratum(section)
                    counts[group] += 1
                    counts["polish_pages"] += 1
                    if title in ANCHORS:
                        fixed[title] = ET.tostring(page, encoding="utf-8")
                    else:
                        rank = hashlib.sha256(("linguawiki-direct-v1\0" + title).encode()).hexdigest()
                        candidates = groups[group]
                        if len(candidates) < per_stratum or (rank, title) < candidates[-1][:2]:
                            candidates.append((rank, title, ET.tostring(page, encoding="utf-8")))
                            candidates.sort(key=lambda x: x[:2])
                            del candidates[per_stratum:]
            root.remove(page)
        for title in sorted(fixed):
            out.write(fixed[title])
        for group in STRATA:
            for _, _, raw in groups[group]:
                out.write(raw)
        out.write(b"</mediawiki>\n")
    return {"schema": "linguawiki.direct-sample.v1", "source_sha256": digest(source),
            "sample_sha256": digest(destination), "counts": dict(counts), "nonmain_namespaces": dict(nonmain),
            "anchors": sorted(fixed), "missing_anchors": sorted(ANCHORS - fixed.keys()),
            "strata": {g: [t for _, t, _ in groups[g]] for g in STRATA},
            "method": "lowest SHA256 ranks by title within raw morphology-template strata; fixed reference anchors excluded from sampled strata"}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--manifest", required=True, type=Path)
    p.add_argument("--per-stratum", type=int, default=20)
    a = p.parse_args()
    result = sample(a.source, a.output, a.per_stratum)
    a.manifest.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps(result, ensure_ascii=False))
