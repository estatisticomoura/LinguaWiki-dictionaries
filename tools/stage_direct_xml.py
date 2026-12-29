#!/usr/bin/env python3
"""Stage a verified single-file local Wikimedia dump into the direct pipeline."""
import argparse
import json
from pathlib import Path

from filter_direct_xml import filter_part, join_fragments
from polish_direct_sample import digest


def stage(source, work, edition, expected_sha1, titles=None):
    if not expected_sha1 or len(expected_sha1)!=40 or any(ch not in "0123456789abcdef" for ch in expected_sha1):
        raise ValueError("A published SHA-1 checksum is required")
    work.mkdir(parents=True,exist_ok=False)
    fragment=work/"source.fragment.bz2"
    info=filter_part(source,fragment,edition,titles,expected_sha1)
    output=work/"source.xml.bz2"
    join_fragments([(fragment,info)],output)
    manifest={"schema":"linguawiki.direct-full.v1" if titles is None else "linguawiki.direct-sample.single.v1",
              "edition":edition,"sample_only":titles is not None,"source_sha256":info["source_sha256"],
              "sample_sha256":digest(output),"counts":info["counts"],"anchors":info["matched_titles"],"strata":{},
              "source_parts":[{k:v for k,v in info.items() if k!="matched_titles"}]}
    (work/"manifest.json").write_text(json.dumps(manifest,ensure_ascii=False)+"\n")
    return manifest


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("source",type=Path);p.add_argument("work",type=Path)
    p.add_argument("--edition",choices=("pl","en"),required=True)
    p.add_argument("--sha1",required=True,help="Published SHA-1 of the local source file")
    p.add_argument("--titles",type=Path,help="Optional JSON list for a sample")
    a=p.parse_args()
    result=stage(a.source,a.work,a.edition,a.sha1,set(json.loads(a.titles.read_text())) if a.titles else None)
    print(json.dumps({"counts":result["counts"],"sample_sha256":result["sample_sha256"],"sample_only":result["sample_only"]},ensure_ascii=False))
