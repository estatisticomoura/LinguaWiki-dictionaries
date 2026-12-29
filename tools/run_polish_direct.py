#!/usr/bin/env python3
"""Run pinned upstream local Wiktextract with an optional narrow template extension.
Uses the upstream sequential page API for sample runs; requires a fresh work path.
See docs/POLISH-DIRECT-EXTRACTION.md for dependencies and full dump CLI.
"""
import argparse
import json
from pathlib import Path
import sys
import time

from polish_direct_sample import digest

WX_REV = "859b68591078534f3e7b198e80e770f53e023709"
WTP_REV = "76598f8b5db371f2b7c87d438dc20924c3118717"
SCRIBUNTO_REV = "d35ca1f8d5fd23f1a9915e497cc00cac238f28c4"


def enable_pronoun_template():
    # Interpret the explicit cells, including identity cells and qualifiers.
    from polish_direct_demonstrative import extract as extract_demonstrative
    from wiktextract.extractor.pl import inflection
    upstream = inflection.extract_inflection_template

    def extended(wxr, node, sense_index):
        if node.template_name == "odmiana-zaimek-wskazujący-polski":
            return extract_demonstrative(wxr, node, sense_index)
        return upstream(wxr, node, sense_index)

    inflection.extract_inflection_template = extended


def extract(sample_file, manifest_file, work, extended=False, edition="pl"):
    if extended and edition != "pl":
        raise ValueError("Polish template adapter belongs only to Polish edition")
    manifest = json.loads(manifest_file.read_text())
    if digest(sample_file) != manifest["sample_sha256"]:
        raise ValueError("Sample dump does not match manifest")
    work.mkdir(parents=True, exist_ok=False)
    db, out, errors = [work / n for n in ("wtp.sqlite", "direct.jsonl", "errors.json")]
    titles = manifest["anchors"] + [t for group in manifest["strata"].values() for t in group]
    args = ["wiktwords", str(sample_file.resolve()), "--edition", edition, "--language-code", "pl", "--all",
            "--db-path", str(db.resolve()), "--out", str(out.resolve()), "--errors", str(errors.resolve())]
    args.extend("--page=" + t for t in titles)
    if extended:
        enable_pronoun_template()
    from wiktextract.wiktwords import main
    old_args = sys.argv
    try:
        sys.argv = args
        start = time.monotonic()
        main()
        elapsed = time.monotonic() - start
    finally:
        sys.argv = old_args
    result = {"sample_sha256": manifest["sample_sha256"], "output_sha256": digest(out),
              "edition": edition, "requested_titles": len(titles), "elapsed_seconds": round(elapsed, 3),
              "extension": "demonstrative_pronoun_template_v2" if extended else None,
              "expected_source_revisions": {"wiktextract": WX_REV, "wikitextprocessor": WTP_REV, "scribunto": SCRIBUNTO_REV}}
    (work / "run.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sample", type=Path)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("work", type=Path)
    parser.add_argument("--extended", action="store_true")
    parser.add_argument("--edition", choices=("pl", "en"), default="pl")
    args = parser.parse_args()
    extract(args.sample, args.manifest, args.work, args.extended, args.edition)
