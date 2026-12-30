#!/usr/bin/env python3
"""Stream a Wikimedia content-dump part, retaining the entries of one language and dependencies.
A fragment is a bzip2 stream of complete <page> elements, not a standalone XML
document. Join verified fragments with one compressed XML root before extraction.
No network access, no Kaikki. An optional explicit title set is for sample runs.
"""
import argparse
import bz2
from collections import Counter
import gzip
import hashlib
import json
from pathlib import Path
import re

from language import form_page, has_section
from sample_xml_pl import polish_section, digest

EN_POLISH = re.compile(r"(?m)^==[ \t]*Polish[ \t]*==[ \t]*\r?$")
DEPS = {"10", "828", "100"}  # Template, Module, Appendix/Aneks
# Thesaurus pages are dependencies only, never Polish lexical headwords.
EDITION_DEPS = {"en": {"110"}}


def has_polish(text, edition):
    if edition == "en":
        return bool(EN_POLISH.search(text))
    if edition == "pl":
        return polish_section(text) is not None
    raise ValueError("Unsupported edition")


def has_entry(text, edition, language):
    return has_polish(text, edition) if language == "pl" else has_section(language, edition, text)


def filter_part(source, destination, edition, titles=None, expected_sha1=None, language="pl"):
    from lxml import etree
    counter = "polish" if language == "pl" else "entries"
    if source.resolve() == destination.resolve() or destination.exists():
        raise FileExistsError("Require a fresh destination")
    with source.open("rb") as f:
        sha1 = hashlib.file_digest(f, "sha1").hexdigest()
    if expected_sha1 and sha1 != expected_sha1:
        raise ValueError("Published source SHA1 mismatch")
    counts = Counter()
    matched = []
    tmp = destination.with_name(destination.name + ".partial")
    forms = destination.with_name(destination.name + ".forms")          # pages of inflected forms, as text
    position = destination.with_name(destination.name + ".position")    # bytes read so far, for the progress bar
    try:
        with source.open("rb") as raw, bz2.open(raw, "rb") as stream, bz2.open(tmp, "wb", compresslevel=3) as out, \
                gzip.open(forms, "wt", encoding="utf-8") as form_pages:
            for _, page in etree.iterparse(stream, events=("end",), tag="{*}page",
                                           resolve_entities=False, no_network=True):
                title = page.findtext("{*}title")
                ns = page.findtext("{*}ns")
                counts["pages"] += 1
                if counts["pages"] % 5000 == 0:
                    position.write_text(str(raw.tell()))
                keep = ns in (DEPS | EDITION_DEPS.get(edition, set()))
                if keep:
                    counts["dependency:" + ns] += 1
                elif ns == "0":
                    counts["main"] += 1
                    if titles is None or title in titles:
                        text = page.findtext("{*}revision/{*}text") or ""
                        if language != "pl" and (section := form_page(language, edition, text)) is not None:
                            counts["form pages"] += 1
                            form_pages.write(json.dumps([title, section], ensure_ascii=False) + "\n")
                        elif has_entry(text, edition, language):
                            counts[counter] += 1
                            matched.append(title)
                            keep = True
                if keep:
                    out.write(etree.tostring(page, encoding="utf-8", with_tail=False))
                page.clear(keep_tail=False)
                while page.getprevious() is not None:
                    del page.getparent()[0]
        tmp.rename(destination)
        if not counts["form pages"]:
            forms.unlink()
    finally:
        tmp.unlink(missing_ok=True)
        position.unlink(missing_ok=True)
    return {"edition": edition, "source_file": source.name, "source_sha1": sha1,
            "source_sha256": digest(source), "source_bytes": source.stat().st_size,
            "fragment_sha256": digest(destination), "counts": dict(counts),
            "matched_titles": sorted(matched), "sample_only": titles is not None}


def join_fragments(fragments, output):
    if output.exists():
        raise FileExistsError(output)
    for fragment, metadata in fragments:
        if digest(fragment) != metadata["fragment_sha256"]:
            raise ValueError("Fragment checksum mismatch")
    tmp = output.with_name(output.name + ".partial")
    with tmp.open("xb") as out:
        try:
            out.write(bz2.compress(b'<?xml version="1.0" encoding="UTF-8"?><mediawiki>\n'))
            for fragment, metadata in fragments:
                with fragment.open("rb") as f:
                    for chunk in iter(lambda: f.read(1024 * 1024), b""):
                        out.write(chunk)
            out.write(bz2.compress(b"</mediawiki>\n"))
            out.flush()
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    tmp.rename(output)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path)
    p.add_argument("destination", type=Path)
    p.add_argument("--edition", required=True, choices=("en", "pl"))
    p.add_argument("--titles", type=Path, help="Optional JSON array of target titles")
    p.add_argument("--sha1")
    p.add_argument("--manifest", type=Path, required=True)
    a = p.parse_args()
    titles = set(json.loads(a.titles.read_text())) if a.titles else None
    result = filter_part(a.source, a.destination, a.edition, titles, a.sha1)
    a.manifest.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({k: v for k, v in result.items() if k != "matched_titles"}, ensure_ascii=False))
