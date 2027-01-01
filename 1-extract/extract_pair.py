#!/usr/bin/env python3
"""Extracts one language from its own Wiktionary and from the English one, or only from the English one.

    python3 1-extract/extract_pair.py --language cs

It downloads the two dumps, keeps the pages of the language, reads them with Wiktextract, compares
the tables of both editions and writes one ZIP file with the result. Every step is checked and
kept, so the same command goes on from where it stopped. One line shows the progress of each step.
With --watch, another terminal shows the same without touching the work. It works inside --work and uses what an
earlier run of `download_and_extract.py` left there.

Polish has its own command, `run_all.py`, because it also uses a reference dictionary.
"""
import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
from collections import Counter
import contextlib
import gzip
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import zipfile

import download_and_extract as base
from language import load
from progress_bar import Bar
from progress_display import extraction_status
import recent_edits

FOLDER = Path(__file__).resolve().parent
PART = 200    # pages read by one process at a time


@contextlib.contextmanager
def quiet(path):
    """Sends what this program and its children print to a file. Gives the real screen to the bar."""
    sys.stdout.flush()
    sys.stderr.flush()
    kept = os.dup(1), os.dup(2)
    with open(path, "a", encoding="utf-8") as target, os.fdopen(os.dup(1), "w", encoding=sys.stdout.encoding) as screen:
        os.dup2(target.fileno(), 1)
        os.dup2(target.fileno(), 2)
        try:
            yield screen
        finally:
            sys.stdout.flush()
            sys.stderr.flush()
            for number, copy in enumerate(kept, 1):
                os.dup2(copy, number)
                os.close(copy)


def downloaded(folder, files):
    """Bytes of these files that are on the disk."""
    total = 0
    for item in files:
        for path in (folder / item["name"], folder / (item["name"] + ".part")):
            if path.exists():
                total += path.stat().st_size
                break
    return total


def filtered(parts, files):
    """Compressed bytes already searched for pages of the language. `files` has names and sizes."""
    total = 0
    for name, size in files:
        position = parts / (name + ".fragment.position")
        if (parts / (name + ".json")).exists():
            total += size
        elif position.exists():
            total += min(size, int(position.read_text() or 0))
    return total


def sources(root, edition, date):
    """Downloads one edition. Returns [(path, sha1)] in page order."""
    folder = root / "downloads" / edition
    receipt = folder / f"files-{date}.json"
    if receipt.exists():
        files = base.read_json(receipt)
    else:
        plan, _ = base.plan_edition(edition, date)
        files = plan["files"]
        folder.mkdir(parents=True, exist_ok=True)
        base.write_json(receipt, files)
    missing = sum(x["size"] for x in files if not (folder / x["name"]).exists())
    if shutil.disk_usage(root).free < missing + 6 * base.GIB:
        raise OSError(f"Free at least {(missing / base.GIB) + 6:.0f} GB of disk and repeat the command.")
    if missing:
        with quiet(root / "downloads" / "messages.log") as screen, Bar(
                f"  {edition}: downloading", sum(x["size"] for x in files), "MB", scale=1e6,
                measure=lambda: downloaded(folder, files), stream=screen):
            return fetch(files, folder)
    base.log(f"  {edition}: already downloaded, checking")
    with quiet(root / "downloads" / "messages.log"):
        return fetch(files, folder)


def fetch(files, folder):
    return [(base.download(x["urls"], folder / x["name"], expected=x["sha1"], algo="sha1", size=x["size"]), x["sha1"]) for x in files]


def keep_language(files, work, edition, language, workers):
    """Joins the pages of the language, with every template and module, in one file."""
    from filter_xml import filter_part, join_fragments
    output, manifest = work / f"{edition}.xml.bz2", work / f"{edition}.json"
    if manifest.exists():
        return output, manifest
    parts = work / f"{edition}-parts"
    parts.mkdir(exist_ok=True)
    waiting = []
    for path, sha1 in files:
        note = parts / (path.name + ".json")
        if note.exists() and base.read_json(note)["source_sha1"] == sha1:
            continue
        fragment = parts / (path.name + ".fragment")
        fragment.unlink(missing_ok=True)
        waiting.append((path, fragment, sha1, note))
    waiting.sort(key=lambda x: -x[0].stat().st_size)
    if waiting:
        sizes = [(path.name, path.stat().st_size) for path, _ in files]
        with Bar(f"  {edition}: finding the pages", sum(size for _, size in sizes), "MB", scale=1e6,
                 measure=lambda: filtered(parts, sizes)), ProcessPoolExecutor(min(workers, len(waiting))) as pool:
            jobs = {pool.submit(filter_part, path, fragment, edition, None, sha1, language): note
                    for path, fragment, sha1, note in waiting}
            for job in as_completed(jobs):
                base.write_json(jobs[job], job.result())
    pieces = [(parts / (path.name + ".fragment"), base.read_json(parts / (path.name + ".json"))) for path, _ in files]
    titles = sorted({title for _, info in pieces for title in info["matched_titles"]})
    if not titles:
        raise ValueError(f"No entry of {language} in the {edition} edition. Check languages/{language}/language.json")
    output.unlink(missing_ok=True)
    join_fragments(pieces, output)
    with open(work / f"{edition}-forms.jsonl.gz", "wb") as target:
        for fragment, _ in pieces:
            if (forms := fragment.with_name(fragment.name + ".forms")).exists():
                target.write(forms.read_bytes())
    base.write_json(manifest, {"edition": edition, "sample_only": False, "sample_sha256": base.digest(output),
                               "anchors": titles, "strata": {},
                               "counts": dict(sum((Counter(info["counts"]) for _, info in pieces), Counter()))})
    shutil.rmtree(parts)
    return output, manifest


def extract(work, edition, language, xml, manifest, workers):
    from extract_shards import prepare, run
    target = work / f"{edition}-records"
    if not (target / "prepare.json").exists():
        shutil.rmtree(target, ignore_errors=True)
        links = FOLDER / "data" / "interwiki" / f"{edition}.json"
        with quiet(work / "messages.log") as screen, Bar(f"  {edition}: loading templates, some minutes", stream=screen):
            prepare(xml, manifest, target, edition, links if links.exists() else None, language)
    with quiet(work / "messages.log") as screen, Bar(
            f"  {edition}: reading", base.read_json(target / "prepare.json")["candidate_count"], "pages",
            measure=lambda: extraction_status(target, PART)["pages"], stream=screen):
        return run(target, workers, PART)


def situation(root, work, editions, date):
    """(label, total, unit, scale, measure) of the step that another terminal is doing now."""
    for edition in editions:
        folder = root / "downloads" / edition
        receipt = folder / f"files-{date}.json"
        if not receipt.exists():
            return f"{edition}: preparing", None, "", 1, None
        files = base.read_json(receipt)
        size = sum(x["size"] for x in files)
        if any(not (folder / x["name"]).exists() for x in files):
            return f"{edition}: downloading", size, "MB", 1e6, lambda: downloaded(folder, files)
    for edition in editions:
        parts = work / f"{edition}-parts"
        if not (work / f"{edition}.json").exists():
            sizes = [(x["name"], x["size"]) for x in base.read_json(root / "downloads" / edition / f"files-{date}.json")]
            return f"{edition}: finding the pages", sum(size for _, size in sizes), "MB", 1e6, lambda: filtered(parts, sizes)
    for edition in editions:
        target = work / f"{edition}-records"
        if not (target / "prepare.json").exists():
            return f"{edition}: loading templates", None, "", 1, None
        if not (target / "run.json").exists():
            total = base.read_json(target / "prepare.json")["candidate_count"]
            return f"{edition}: reading", total, "pages", 1, lambda: extraction_status(target, PART)["pages"]
    return None


def watch(root, work, editions, date):
    """Shows the step of a run that goes on somewhere else. It only reads files."""
    while step := situation(root, work, editions, date):
        label, total, unit, scale, measure = step
        with Bar(label, total, unit, scale=scale, measure=measure):
            while (now := situation(root, work, editions, date)) and now[0] == label:
                time.sleep(2)
    print("Everything was read. The last step takes a few minutes.")


def problems(folder):
    """What the extractor complained about, most frequent first, with one example each."""
    count, example = Counter(), {}
    for path in sorted((folder / "shards").glob("*.diagnostics.jsonl.gz")):
        with gzip.open(path, "rt", encoding="utf-8") as stream:
            for line in stream:
                row = json.loads(line)
                if row["status"] != "ok":
                    count[row["status"]] += 1
                    example.setdefault(row["status"], row["title"])
                for kind, items in row["diagnostics"].items():
                    for item in items:
                        key = f"{kind}: {item.get('msg', item) if isinstance(item, dict) else item}"[:300]
                        count[key] += 1
                        example.setdefault(key, row["title"])
    return [[n, key, example[key]] for key, n in count.most_common(400)]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--language", required=True)
    parser.add_argument("--work", type=Path, default=Path.home() / "LinguaWiki-local")
    parser.add_argument("--output", type=Path, default=Path.home())
    parser.add_argument("--workers", type=int)
    parser.add_argument("--watch", action="store_true", help="show the progress of a run started in another terminal")
    options = parser.parse_args()
    settings = load(options.language)
    root = options.work.expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    if options.watch:
        return watch(root, root / "languages" / options.language, list(settings["sections"]), settings["dumps"])
    started = time.monotonic()
    python = root / "venv" / "bin" / "python"
    if Path(sys.prefix).resolve() != (root / "venv").resolve():
        base.log("1/5 Extractor")
        with base.lock(root):
            base.install_environment(root, FOLDER.parent, "off")
        os.execve(python, [str(python), *sys.argv],
                  dict(os.environ, PYTHONUNBUFFERED="1", NLTK_DATA=str(root / "venv" / "nltk_data"), OMP_NUM_THREADS="1"))
    with base.lock(root):
        workers = base.choose_workers(options.workers)[0]
        editions = list(settings["sections"])
        work = root / "languages" / options.language
        work.mkdir(parents=True, exist_ok=True)
        base.log("2/5 Dumps of " + settings["dumps"])
        files = {edition: sources(root, edition, settings["dumps"]) for edition in editions}
        base.log(f"3/5 Pages in {settings['name']}, with {workers} processes")
        kept = {edition: keep_language(files[edition], work, edition, options.language, workers) for edition in editions}
        report = {"language": options.language, "dumps": settings["dumps"], "editions": {}}
        base.log("4/5 Reading. This is the long part. The time left is that of each edition.")
        for edition in editions:
            result = extract(work, edition, options.language, *kept[edition], workers)
            report["editions"][edition] = {"files": [[path.name, sha1] for path, sha1 in files[edition]],
                                           "pages": base.read_json(kept[edition][1]).get("counts"), "run": result,
                                           "problems": problems(work / f"{edition}-records")}
        base.log("5/5 Comparison of the editions" if len(editions) == 2 else "5/5 Result")
        records = [work / f"{edition}-records" / "direct.jsonl.gz" for edition in editions]
        lists = work / "lists"
        base.log("Edits made just before the dumps")
        report["recent edits"] = {}
        for edition in editions:
            try:
                report["recent edits"][edition] = recent_edits.run(
                    [path for path, _ in files[edition]], edition, options.language, settings["dumps"], workers, lists)
            except OSError as error:    # the site may be down, and the extraction is still good
                report["recent edits"][edition] = {"error": str(error)}
                base.log(f"  {edition}: not checked. {error}")
        failure = subprocess.run([sys.executable, FOLDER / "compare_editions.py", *records, "--language", options.language,
                                  "--out", lists]).returncode if len(records) == 2 else 0
        base.write_json(work / "report.json", report)
        target = options.output / f"LinguaWiki-{options.language}-extraction.zip"
        partial = target.with_name(target.name + ".partial")
        with zipfile.ZipFile(partial, "w", zipfile.ZIP_STORED) as archive:
            archive.write(work / "report.json", "report.json", zipfile.ZIP_DEFLATED)
            for edition, path in zip(editions, records):
                archive.write(path, f"{edition}.jsonl.gz")
                if (forms := work / f"{edition}-forms.jsonl.gz").exists() and forms.stat().st_size:
                    archive.write(forms, forms.name)
            for path in sorted(lists.glob("*")) if lists.is_dir() else []:
                archive.write(path, f"lists/{path.name}", zipfile.ZIP_DEFLATED)
        partial.replace(target)
    base.log(f"\nReady in {(time.monotonic() - started) / 60:.0f} minutes: {target} ({target.stat().st_size / 1e6:.0f} MB)")
    if failure:
        base.log("The lists could not be made, but the extraction is complete in this file.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("\nInterrupted. The same command goes on from here.")
    except (RuntimeError, ValueError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(f"\nError: {error}\nThe same command goes on from here. Details are in the files messages.log of the work folder.")
