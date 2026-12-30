#!/usr/bin/env python3
"""Rebuild a published dictionary from public files and compare the result.

    python3 -m pip install -r requirements.txt
    python3 build.py pl

Downloads the frozen base pack and a word list, proposes the missing noun forms, applies the
corrections and writes the final pack. Everything stays inside the folder given by --work.
"""
import argparse
import contextlib
import gzip
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import urllib.request

ROOT = Path(__file__).resolve().parent
TABLES = ("word", "surface", "article", "paradigm", "extra")


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(1 << 20):
            value.update(block)
    return value.hexdigest()


def fetch(source, path):
    if not path.is_file() or digest(path) != source["sha256"]:
        print("Downloading", source["url"], flush=True)
        partial = path.with_name(path.name + ".partial")
        with urllib.request.urlopen(source["url"], timeout=120) as response, partial.open("wb") as target:
            shutil.copyfileobj(response, target, 1 << 20)
        if digest(partial) != source["sha256"]:
            raise ValueError(f"Unexpected content in {source['url']}")
        partial.replace(path)
    return path


def unpack(archive, path):
    with gzip.open(archive, "rb") as source, path.open("wb") as target:
        shutil.copyfileobj(source, target, 1 << 20)
    return path


def compress(path):
    target = path.with_name(path.name + ".gz")
    with path.open("rb") as source, target.open("wb") as raw:
        with gzip.GzipFile(filename="", fileobj=raw, mode="wb", compresslevel=9, mtime=0) as packed:
            shutil.copyfileobj(source, packed, 1 << 20)
    return target


def different_tables(one, two):
    """Names of the tables whose rows are not equal."""
    with contextlib.closing(sqlite3.connect(one)) as a, contextlib.closing(sqlite3.connect(two)) as b:
        result = []
        for table in TABLES:
            rows = (db.execute(f"SELECT * FROM {table} ORDER BY 1") for db in (a, b))
            if any(x != y for x, y in zip(*rows, strict=False)) or \
                    len({db.execute(f"SELECT count(*) FROM {table}").fetchone() for db in (a, b)}) > 1:
                result.append(table)
        return result


def tool(*arguments):
    subprocess.run([sys.executable, *map(str, arguments)], cwd=ROOT, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("language", help="folder in languages/, such as pl")
    parser.add_argument("--work", type=Path, help="default: build/LANGUAGE")
    parser.add_argument("--base", type=Path, help="another uncompressed base pack; skips the comparison")
    parser.add_argument("--supplement", type=Path, help="supplement.csv made for that base pack")
    options = parser.parse_args()
    if bool(options.base) != bool(options.supplement):
        parser.error("Use --base and --supplement together. Record numbers change with the base pack.")
    folder = ROOT / "languages" / options.language
    if not (folder / "pack.json").is_file():
        parser.error("No such dictionary in languages/")
    work = (options.work or ROOT / "build" / options.language).expanduser().resolve()
    work.mkdir(parents=True, exist_ok=True)
    pack = json.loads((folder / "pack.json").read_text())

    print("1/4 Sources", flush=True)
    if options.base:
        base, supplement = options.base.resolve(), options.supplement.resolve()
    else:
        base = unpack(fetch(pack["base"], work / "base.sqlite.gz"), work / "base.sqlite")
        supplement = unpack(folder / "supplement.csv.gz", work / "supplement.csv")
    archive = fetch(pack["word_list"], work / "word-list.tgz")
    words = work / "word-list.txt"
    with tarfile.open(archive) as files, words.open("wb") as target:
        shutil.copyfileobj(files.extractfile(pack["word_list"]["member"]), target)

    print("2/4 Missing forms", flush=True)
    tool("3-inflect/propose_forms.py", "--language", options.language, "--pack", base, "--supplement", supplement, "--words", words,
         "--out", work / "engine")

    print("3/4 Final pack", flush=True)
    result = work / "dictionary.sqlite"
    result.unlink(missing_ok=True)
    plural = [] if options.base else ["--plural", folder / "plural.csv"]
    tool("4-pack/build_pack.py", "--pack", base, "--supplement", supplement,
         "--engine", work / "engine", *plural, "--out", result)
    with contextlib.closing(sqlite3.connect(result)) as db:
        # Text of the notice in the published pack, needed for an identical file.
        db.execute("UPDATE meta SET value=replace(value,': see tools/corrections in the LinguaWiki source.','.') "
                   "WHERE key='attribution'")
        db.commit()
    packed = compress(result)
    print(f"{packed}\nSHA-256 {digest(packed)}", flush=True)
    if options.base:
        return

    print("4/4 Comparison with the published pack", flush=True)
    if digest(packed) == pack["published"]["sha256"]:
        print("Identical to the published file, byte for byte.")
        return
    # Another SQLite or zlib version may store the same rows in different bytes.
    published = unpack(fetch(pack["published"], work / "published.sqlite.gz"), work / "published.sqlite")
    if tables := different_tables(result, published):
        sys.exit("The content differs in: " + ", ".join(tables))
    print("Same content as the published pack. Only the storage or the notices differ.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, sqlite3.Error, subprocess.CalledProcessError) as error:
        sys.exit(f"Error: {error}")
