#!/usr/bin/env python3
"""Assemble every verified split-dump fragment into a sample or full filtered dump."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re

from filter_direct_xml import join_fragments, digest


def assemble(checksums, parts, output, manifest, titles_file, edition):
    if manifest.exists() or output.exists():
        raise FileExistsError("Require fresh assembled output and manifest")
    requested = set(json.loads(titles_file.read_text())) if titles_file else None
    expected = []
    pattern = re.compile(r"^[0-9a-f]{40}\s+(" + edition + r"wiktionary-\d{8}-pages-articles-multistream\d+\.xml-p(\d+)p(\d+)\.bz2)$")
    for line in checksums.read_text().splitlines():
        match = pattern.fullmatch(line.strip())
        if match:
            name, first, last = match.groups()
            expected.append((int(first), int(last), line.split()[0], name))
    expected.sort()
    if (not expected or expected[0][0] != 1
        or any(first > last for first, last, _, _ in expected)
        or any(b[0] != a[1]+1 for a,b in zip(expected, expected[1:]))):
        raise ValueError("Missing or non-contiguous registered split-dump parts")
    counts = Counter()
    matched = set()
    fragments = []
    source_parts = []
    for _, _, sha, name in expected:
        info = json.loads((parts / (name + ".json")).read_text())
        if (info["source_sha1"],info["source_file"],info["edition"],info["sample_only"]) != (sha,name,edition,requested is not None):
            raise ValueError("Fragment provenance mismatch")
        titles = set(info["matched_titles"])
        if (requested is not None and not titles <= requested) or titles & matched:
            raise ValueError("Unexpected or duplicate matched title")
        matched.update(titles)
        counts.update(info["counts"])
        fragments.append((parts / (name+".fragment.bz2"),info))
        source_parts.append(info)
    join_fragments(fragments, output)
    result = {"schema":"linguawiki.direct-split-sample.v1" if requested is not None else "linguawiki.direct-split-full.v1","edition":edition,
              "sample_only":requested is not None,
              "sample_sha256":digest(output),"anchors":sorted(matched),"strata":{},
              "requested_titles":sorted(requested) if requested is not None else None,
              "missing_titles":sorted(requested-matched) if requested is not None else [],
              "counts":dict(counts),"source_parts":source_parts,
              "published_sha1_list_sha256":digest(checksums)}
    manifest.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n")
    return result


if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("checksums","parts","output","manifest"):
        p.add_argument(name,type=Path)
    p.add_argument("titles_file",type=Path,nargs="?")
    p.add_argument("--edition",choices=("pl","en"),required=True)
    a=p.parse_args()
    result=assemble(**vars(a))
    print(json.dumps({"schema":result["schema"],"counts":result["counts"],"sample_sha256":result["sample_sha256"]},ensure_ascii=False))
