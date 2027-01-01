#!/usr/bin/env python3
"""Lists the entries that may have been vandalised just before the dump was made.

    python3 1-extract/recent_edits.py --language cs

A dump has the last version of each page. If somebody spoiled a page a few hours earlier, the dump
has the spoiled text, and the dictionary would keep it until the next dump. This program looks at
the pages edited in the last weeks before the dump and asks the Wiktionary what happened to that
edit afterwards:

    undone      the edit was undone later, or the page was deleted. The entry needs a correction
    anonymous   the last edit was made without an account a few days before the dump, and nobody
                undid it. Most of these edits are good. The entry needs only a look

An edit is listed only if it changed the section of this language. The list has the text of the
section before the edit, in the dump and now. It does not have the name or the address of anybody.

It does not find a wrong edit followed by a good one, or one that nobody noticed.

`extract_pair.py` runs it for every new dictionary. The command above is for the others: it uses
the dumps that are in --work, and downloads the ones that are missing.
"""
import argparse
import bz2
from concurrent.futures import ProcessPoolExecutor, as_completed
import csv
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import sys
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
import zipfile

import download_and_extract as base
from language import load
from progress_bar import Bar

WEEKS = 8           # an undone edit is looked for in the last eight weeks before the dump
DAYS = 14           # an anonymous one, in the last two weeks
TOGETHER = 50       # versions asked at once, the limit of the site
PAUSE = 0.5         # seconds between two questions. The site allows 200 a minute
ATTEMPTS = 10
TEMPORARY = re.compile(r"~\d{4}-")      # name given to a person without an account
# Polish has no language.json, because it has its own commands.
POLISH = {"name": "Polish", "sections": {"pl": r"^==[^\n=][^\n]*\{\{język polski\}\}[^\n]*==[ \t]*$",
                                         "en": r"^==[ \t]*Polish[ \t]*==[ \t]*$"}}


def settings(language):
    return POLISH if language == "pl" else load(language)


def section(text, heading):
    """The part of a page about the language, or "" when there is none."""
    text = (text or "").replace("\r", "")
    if not (start := heading.search(text)):
        return ""
    level = len(start.group()) - len(start.group().lstrip("="))     # Portuguese Wiktionary opens a language with one =
    end = re.compile("^={1,%d}[^=]" % level, re.M).search(text, start.end())
    return text[start.end():end.start() if end else None].strip()


def heading(pattern):
    return re.compile(pattern, re.M | re.I)


def recent(path, pattern, since, position=None):
    """Pages of a dump with this language and a last edit after `since`, without the author.

    An edit made by a program is left out: nobody undoes it, and there are thousands."""
    wanted, found, pages = heading(pattern), [], 0
    from lxml import etree
    with path.open("rb") as raw, bz2.open(raw, "rb") as stream:
        for _, page in etree.iterparse(stream, events=("end",), tag="{*}page", resolve_entities=False, no_network=True):
            pages += 1
            if position and pages % 5000 == 0:
                position.write_text(str(raw.tell()))
            date = page.findtext("{*}revision/{*}timestamp") or ""
            if page.findtext("{*}ns") == "0" and date >= since:
                author = page.find("{*}revision/{*}contributor")
                name = (author.findtext("{*}username") if author is not None else None) or ""
                text = "" if name.lower().endswith("bot") else section(page.findtext("{*}revision/{*}text"), wanted)
                if text:
                    found.append({"word": page.findtext("{*}title"), "date": date, "dump": text, "page": int(page.findtext("{*}id")),
                                  "version": int(page.findtext("{*}revision/{*}id")),
                                  "parent": int(page.findtext("{*}revision/{*}parentid") or 0),
                                  "anonymous": author is not None and (author.find("{*}ip") is not None or bool(TEMPORARY.match(name)))})
            page.clear(keep_tail=False)
            while page.getprevious() is not None:
                del page.getparent()[0]
    if position:
        position.write_text(str(path.stat().st_size))
    return found


def ask(edition, **query):
    """The pages that the Wiktionary answers. A long answer comes in pieces, and a busy site is asked again."""
    pages, following = [], {}
    while following is not None:
        url = f"https://{edition}.wiktionary.org/w/api.php?" + urlencode(
            {"action": "query", "format": "json", "formatversion": 2, "maxlag": 5, **query, **following})
        for attempt in range(ATTEMPTS):
            time.sleep(PAUSE)
            wait = min(60, 5 * 2 ** attempt)
            try:
                answer = json.loads(base.fetch_bytes(url, 200 * base.MIB))
                if "error" not in answer:
                    break
                problem = answer["error"].get("info", "error")
            except HTTPError as error:
                problem = error
                if (asked := error.headers.get("Retry-After") or "").isdigit():
                    wait = int(asked) + 1       # the site says how long to wait
            except (OSError, ValueError) as error:
                problem = error
            if attempt == ATTEMPTS - 1 or wait > 900:
                raise OSError(f"{edition}.wiktionary.org does not answer: {problem}")
            time.sleep(wait)
        pages += answer.get("query", {}).get("pages", [])
        following = answer.get("continue")
    return pages


def groups(items):
    items = sorted(set(items))
    return [items[i:i + TOGETHER] for i in range(0, len(items), TOGETHER)]


def versions(edition, numbers, content, ask, bar):
    """{version: its data} for the ones that can still be read. A deleted page has none."""
    found = {}
    for group in groups(numbers):
        pages = ask(edition, prop="revisions", revids="|".join(map(str, group)),
                    rvprop="ids|tags" + ("|content" if content else ""), **({"rvslots": "main"} if content else {}))
        for page in pages:
            for version in page.get("revisions", []):
                found[version["revid"]] = version
        bar.add(len(group))
    return found


def present(edition, numbers, ask, bar):
    """{number of the page: its text now}, without the pages that no longer exist."""
    found = {}
    for group in groups(numbers):
        for page in ask(edition, prop="revisions", pageids="|".join(map(str, group)), rvprop="content", rvslots="main"):
            if page.get("revisions"):
                found[page["pageid"]] = content(page["revisions"][0])
        bar.add(len(group))
    return found


def content(version):
    return version.get("slots", {}).get("main", {}).get("content")


def judge(rows, edition, pattern, until, ask=ask, stream=None):
    """The rows that need a look, with the reason and the three texts."""
    wanted = heading(pattern)
    near = (datetime.strptime(until, "%Y%m%d") - timedelta(days=DAYS)).strftime("%Y-%m-%d")
    with Bar(f"  {edition}: recent edits", len({row["version"] for row in rows}), "edits", stream=stream) as bar:
        later = versions(edition, (row["version"] for row in rows), False, ask, bar)
    chosen = []
    for row in rows:
        if row["version"] not in later or "mw-reverted" in later[row["version"]].get("tags", []):
            chosen.append(row | {"reason": "undone"})
        elif row["anonymous"] and row["date"] >= near:
            chosen.append(row | {"reason": "anonymous"})
    parents = [row["parent"] for row in chosen if row["parent"]]
    with Bar(f"  {edition}: comparing", len(set(parents)) + len(chosen), "texts", stream=stream) as bar:
        before = versions(edition, parents, True, ask, bar)
        now = present(edition, (row["page"] for row in chosen), ask, bar)
    listed = []
    for row in chosen:
        old = before.get(row["parent"], {})
        row["before"], row["now"] = section(content(old), wanted), section(now.get(row["page"]), wanted)
        if row["reason"] == "undone" and row["now"] == row["dump"]:
            continue    # somebody put the text back, or only another language was wrong
        # The edit may have changed only another language of the page. But when the edit before it was
        # undone too, somebody made several in a row and one of them may have been here.
        if row["before"] != row["dump"] or row["reason"] == "undone" and "mw-reverted" in old.get("tags", []):
            listed.append({key: row[key] for key in ("word", "reason", "date", "version", "before", "dump", "now")})
    return sorted(listed, key=lambda row: (row["reason"] != "undone", row["word"]))


def run(files, edition, language, date, workers, folder, ask=ask, stream=None):
    """Writes recent-edits-EDITION.csv and .jsonl in `folder`. `files` are the dumps of the edition."""
    folder.mkdir(parents=True, exist_ok=True)
    pattern = settings(language)["sections"][edition].removesuffix("$") + r"\r?$"
    since = (datetime.strptime(date, "%Y%m%d") - timedelta(weeks=WEEKS)).strftime("%Y-%m-%d")
    found = folder / f"recent-edits-{edition}.found.json"
    if not found.exists():
        marks = {path: folder / f"{path.name}.read" for path in files}
        try:
            with Bar(f"  {edition}: last edits of each page", sum(path.stat().st_size for path in files), "MB", scale=1e6, stream=stream,
                     measure=lambda: sum(int(x.read_text() or 0) for x in marks.values() if x.exists())), \
                    ProcessPoolExecutor(min(workers, len(files))) as pool:
                jobs = [pool.submit(recent, path, pattern, since, mark) for path, mark in marks.items()]
                rows = [row for job in as_completed(jobs) for row in job.result()]
        finally:
            for mark in marks.values():
                mark.unlink(missing_ok=True)
        base.write_json(found, rows)
    rows = base.read_json(found)
    listed = judge(rows, edition, pattern, date, ask, stream)
    with open(folder / f"recent-edits-{edition}.jsonl", "w", encoding="utf-8") as target:
        target.writelines(json.dumps(row, ensure_ascii=False) + "\n" for row in listed)
    with open(folder / f"recent-edits-{edition}.csv", "w", encoding="utf-8", newline="") as target:
        table = csv.writer(target)
        table.writerow(["word", "reason", "date of the edit", "what changed"])
        for row in listed:
            table.writerow([row["word"], row["reason"], row["date"][:10],
                            f"https://{edition}.wiktionary.org/w/index.php?diff=prev&oldid={row['version']}"])
    found.unlink()
    undone = sum(row["reason"] == "undone" for row in listed)
    return {"dump": date, "asked": datetime.now(timezone.utc).strftime("%Y-%m-%d"), "pages edited in the last weeks": len(rows),
            "undone": undone, "anonymous": len(listed) - undone}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--language", required=True)
    parser.add_argument("--date", help="date of the dumps, as 20261201. The usual one is that of the language")
    parser.add_argument("--work", type=Path, default=Path.home() / "LinguaWiki-local")
    parser.add_argument("--output", type=Path, default=Path.home())
    parser.add_argument("--workers", type=int)
    options = parser.parse_args()
    known = settings(options.language)
    date = options.date or known.get("dumps") or base.FROZEN_DATE
    root = options.work.expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    python = root / "venv" / "bin" / "python"
    if Path(sys.prefix).resolve() != (root / "venv").resolve():
        with base.lock(root):
            base.install_environment(root, Path(__file__).resolve().parents[1], "off")
        os.execve(python, [str(python), *sys.argv], dict(os.environ, PYTHONUNBUFFERED="1"))
    from extract_pair import sources
    folder = root / "languages" / options.language / f"recent-edits-{date}"
    report = {}
    with base.lock(root):
        workers = base.choose_workers(options.workers)[0]
        for edition in known["sections"]:
            files = [path for path, _ in sources(root, edition, date)]
            report[edition] = run(files, edition, options.language, date, workers, folder)
        base.write_json(folder / "report.json", report)
        target = options.output / f"LinguaWiki-{options.language}-recent-edits.zip"
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(folder.glob("*")):
                archive.write(path, path.name)
    for edition, numbers in report.items():
        print(f"{edition}: {numbers['undone']} undone, {numbers['anonymous']} anonymous")
    print(f"Ready: {target}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("\nInterrupted. The same command goes on from here.")
    except (RuntimeError, ValueError, OSError) as error:
        sys.exit(f"\nError: {error}\nThe same command goes on from here.")
