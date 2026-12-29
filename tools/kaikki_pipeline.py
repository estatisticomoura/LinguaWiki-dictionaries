#!/usr/bin/env python3
"""Download, build, verify, catalog, and publish LinguaWiki dictionary packs.

The pipeline deliberately runs off-device. It accepts the raw Wiktextract JSONL
published by Kaikki, retains only entries from the selected monolingual edition,
and delegates the schema conversion to ``build_dictionary_pack.py``.

No GPU is required. Processing is dominated by gzip decompression, two
sequential JSONL passes, SQLite writes, and final compression.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Iterable


REPOSITORY = "estatisticomoura/LinguaWiki-dictionaries"
DEFAULT_RELEASE_TAG = "v0.6.0-prototype"
SCHEMA_VERSION = 2


@dataclass(frozen=True)
class Edition:
    code: str
    native_name: str
    english_name: str
    flag: str | None

    @property
    def pack_id(self) -> str:
        return f"{self.code}-{self.code}"

    @property
    def source_url(self) -> str:
        if self.code == "en":
            # The English-edition raw file contains all headword languages;
            # the builder streams it and retains lang_code=en only.
            return "https://kaikki.org/dictionary/raw-wiktextract-data.jsonl.gz"
        return (
            "https://kaikki.org/dictionary/downloads/"
            f"{self.code}/{self.code}-extract.jsonl.gz"
        )

    @property
    def wiktionary_url(self) -> str:
        return f"https://{self.code}.wiktionary.org/"


# Exactly the twenty raw Wiktionary editions currently listed by Kaikki,
# excluding Simple English. Keep this list synchronized with
# SupportedLanguageCatalog.kt.
EDITIONS: dict[str, Edition] = {
    item.code: item
    for item in (
        Edition("en", "English", "English", "🇬🇧"),
        Edition("cs", "Čeština", "Czech", "🇨🇿"),
        Edition("de", "Deutsch", "German", "🇩🇪"),
        Edition("el", "Ελληνικά", "Greek", "🇬🇷"),
        Edition("es", "Español", "Spanish", "🇪🇸"),
        Edition("fr", "Français", "French", "🇫🇷"),
        Edition("id", "Bahasa Indonesia", "Indonesian", "🇮🇩"),
        Edition("it", "Italiano", "Italian", "🇮🇹"),
        Edition("ja", "日本語", "Japanese", "🇯🇵"),
        Edition("ko", "한국어", "Korean", "🇰🇷"),
        Edition("ku", "Kurdî", "Kurdish", None),
        Edition("ms", "Bahasa Melayu", "Malay", "🇲🇾"),
        Edition("nl", "Nederlands", "Dutch", "🇳🇱"),
        Edition("pl", "Polski", "Polish", "🇵🇱"),
        Edition("pt", "Português", "Portuguese", "🇵🇹"),
        Edition("ru", "Русский", "Russian", "🇷🇺"),
        Edition("th", "ไทย", "Thai", "🇹🇭"),
        Edition("tr", "Türkçe", "Turkish", "🇹🇷"),
        Edition("vi", "Tiếng Việt", "Vietnamese", "🇻🇳"),
        Edition("zh", "中文", "Chinese", "🇨🇳"),
    )
}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def human_bytes(value: int) -> str:
    size = float(value)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if size < 1024 or unit == "TiB":
            return f"{size:.1f} {unit}"
        size /= 1024
    raise AssertionError("unreachable")


def run(command: list[str], *, cwd: Path | None = None) -> None:
    print("+", " ".join(command), file=sys.stderr)
    subprocess.run(command, cwd=cwd, check=True)


def download_with_python(url: str, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    existing = destination.stat().st_size if destination.exists() else 0
    headers = {"User-Agent": "LinguaWiki-pack-builder/0.6"}
    if existing:
        headers["Range"] = f"bytes={existing}-"
    request = urllib.request.Request(url, headers=headers)
    try:
        response = urllib.request.urlopen(request, timeout=90)
    except urllib.error.HTTPError as error:
        if error.code == 416 and existing:
            return
        raise
    append = existing > 0 and getattr(response, "status", None) == 206
    if not append:
        existing = 0
    total_header = response.headers.get("Content-Length")
    total = existing + int(total_header) if total_header else None
    mode = "ab" if append else "wb"
    downloaded = existing
    with response, destination.open(mode) as output:
        while True:
            block = response.read(1024 * 1024)
            if not block:
                break
            output.write(block)
            downloaded += len(block)
            if downloaded % (64 * 1024 * 1024) < len(block):
                message = f"downloaded {human_bytes(downloaded)}"
                if total:
                    message += f" of {human_bytes(total)}"
                print(message, file=sys.stderr)


def download(url: str, destination: Path) -> None:
    if shutil.which("aria2c"):
        run(
            [
                "aria2c",
                "--continue=true",
                "--max-connection-per-server=8",
                "--split=8",
                "--min-split-size=8M",
                "--file-allocation=none",
                f"--dir={destination.parent}",
                f"--out={destination.name}",
                url,
            ]
        )
    else:
        print("aria2c was not found; using the slower resumable Python downloader", file=sys.stderr)
        download_with_python(url, destination)


def artifact_paths(edition: Edition, version: str, work_dir: Path) -> dict[str, Path]:
    basename = f"linguawiki-{edition.pack_id}-{version}"
    return {
        "source": work_dir / "downloads" / (
            "raw-wiktextract-data.jsonl.gz"
            if edition.code == "en"
            else f"{edition.code}-extract.jsonl.gz"
        ),
        "sqlite": work_dir / "build" / f"{basename}.sqlite",
        "archive": work_dir / "dist" / f"{basename}.sqlite.gz",
        "manifest": work_dir / "dist" / f"{edition.pack_id}-{version}.json",
        "notice": work_dir / "dist" / f"NOTICE-{edition.pack_id}-{version}.md",
    }


def build_pack(args: argparse.Namespace) -> None:
    edition = EDITIONS[args.language]
    paths = artifact_paths(edition, args.version, args.work_dir)
    source = args.input or paths["source"]
    if not source.exists():
        if args.no_download:
            raise SystemExit(f"Source file does not exist: {source}")
        download(edition.source_url, source)

    archive_url = (
        f"https://github.com/{args.repository}/releases/download/{args.release_tag}/"
        f"{paths['archive'].name}"
    )
    builder = Path(__file__).with_name("build_dictionary_pack.py")
    paths["sqlite"].parent.mkdir(parents=True, exist_ok=True)
    paths["archive"].parent.mkdir(parents=True, exist_ok=True)
    run(
        [
            sys.executable,
            str(builder),
            str(source),
            str(paths["sqlite"]),
            "--edition",
            edition.code,
            "--language",
            edition.code,
            "--definition-language",
            edition.code,
            "--pack-id",
            edition.pack_id,
            "--version",
            args.version,
            "--dump-date",
            args.dump_date or args.version,
            "--display-name",
            edition.native_name,
            "--wiktionary-url",
            edition.wiktionary_url,
            "--attribution",
            f"{edition.english_name} Wiktionary contributors",
            "--source-url",
            edition.source_url,
            "--source-sha256",
            sha256(source),
            "--gzip-output",
            str(paths["archive"]),
            "--manifest",
            str(paths["manifest"]),
            "--download-url",
            archive_url,
            *(["--skip-vacuum"] if args.skip_vacuum else []),
        ]
    )
    write_notice(edition, paths["manifest"], paths["notice"])
    verify_pack(paths["manifest"], paths["archive"])
    print(f"Built {paths['archive']} ({human_bytes(paths['archive'].stat().st_size)})")
    print(f"Manifest: {paths['manifest']}")
    print(f"Notice: {paths['notice']}")


def write_notice(edition: Edition, manifest_path: Path, output: Path) -> None:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    source = manifest["source"]
    output.write_text(
        "\n".join(
            [
                f"# LinguaWiki data notice: {edition.native_name}",
                "",
                f"- Package: `{manifest['packId']}`",
                f"- Data version: `{manifest['version']}`",
                f"- Source: [{edition.english_name} Wiktionary]({edition.wiktionary_url}) contributors",
                f"- Kaikki/Wiktextract source: {source['url']}",
                f"- Source SHA-256: `{source['sha256']}`",
                f"- Package SHA-256: `{manifest['sha256']}`",
                "- Content license: [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/)",
                "",
                "## Transformations",
                "",
                manifest["changes"],
                "",
                "The LinguaWiki application source code is licensed separately. This notice applies to dictionary data only.",
                "",
            ]
        ),
        encoding="utf-8",
    )


def verify_pack(manifest_path: Path, archive_path: Path) -> None:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["schemaVersion"] == SCHEMA_VERSION
    assert archive_path.stat().st_size == manifest["downloadBytes"]
    assert sha256(archive_path) == manifest["sha256"]

    with tempfile.TemporaryDirectory(prefix="linguawiki-verify-") as directory:
        sqlite_path = Path(directory) / "dictionary.sqlite"
        with gzip.open(archive_path, "rb") as source, sqlite_path.open("wb") as output:
            shutil.copyfileobj(source, output, length=1024 * 1024)
        assert sqlite_path.stat().st_size == manifest["installedBytes"]
        assert sha256(sqlite_path) == manifest["sqliteSha256"]
        db = sqlite3.connect(f"file:{sqlite_path}?mode=ro", uri=True)
        try:
            metadata = dict(db.execute("SELECT key, value FROM meta"))
            assert metadata["schema_version"] == str(SCHEMA_VERSION)
            assert metadata["pack_id"] == manifest["packId"]
            assert metadata["version"] == manifest["version"]
            assert metadata["edition"] == manifest["primaryEdition"]
            assert metadata["language"] == manifest["headwordLanguage"]
            assert metadata["definition_language"] == manifest["definitionLanguage"]
            assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            for table, key in (
                ("entries", "entryCount"),
                ("senses", "senseCount"),
                ("translations", "translationCount"),
                ("forms", "formCount"),
            ):
                assert db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == manifest[key]
        finally:
            db.close()


def catalog(manifest_paths: Iterable[Path], output: Path) -> None:
    packages = []
    for path in manifest_paths:
        item = json.loads(path.read_text(encoding="utf-8"))
        if item.get("experimentalMorphology"):
            raise ValueError("Experimental morphology packages cannot enter the distribution catalog")
        packages.append(
            {
                key: item[key]
                for key in (
                    "packId",
                    "version",
                    "headwordLanguage",
                    "definitionLanguage",
                    "primaryEdition",
                    "displayName",
                    "downloadBytes",
                    "installedBytes",
                    "entryCount",
                    "senseCount",
                    "translationCount",
                    "formCount",
                    "sha256",
                    "url",
                    "licenses",
                )
            }
        )
    packages.sort(key=lambda item: item["headwordLanguage"])
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps({"schemaVersion": SCHEMA_VERSION, "packages": packages}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(output)


def publish(args: argparse.Namespace) -> None:
    # Reject experiments before any remote release operation.
    for language in args.languages:
        paths = artifact_paths(EDITIONS[language], args.version, args.work_dir)
        manifest = json.loads(paths["manifest"].read_text(encoding="utf-8"))
        if manifest.get("experimentalMorphology"):
            raise ValueError("Experimental morphology packages cannot be published")
    if not shutil.which("gh"):
        raise SystemExit("GitHub CLI (`gh`) is required. Install it and run `gh auth login` first.")
    run(["gh", "auth", "status"])
    if args.create_release:
        existing = subprocess.run(
            ["gh", "release", "view", args.release_tag, "--repo", args.repository],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if existing.returncode != 0:
            run(
                [
                    "gh",
                    "release",
                    "create",
                    args.release_tag,
                    "--repo",
                    args.repository,
                    "--title",
                    f"LinguaWiki {args.release_tag.removeprefix('v')}",
                    "--notes",
                    "Monolingual offline dictionary packages for LinguaWiki.",
                    "--prerelease",
                ]
            )
    else:
        run(["gh", "release", "view", args.release_tag, "--repo", args.repository])

    assets: list[str] = []
    for language in args.languages:
        paths = artifact_paths(EDITIONS[language], args.version, args.work_dir)
        verify_pack(paths["manifest"], paths["archive"])
        assets.extend(str(paths[name]) for name in ("archive", "manifest", "notice"))
    run(
        [
            "gh",
            "release",
            "upload",
            args.release_tag,
            "--repo",
            args.repository,
            "--clobber",
            *assets,
        ]
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="command", required=True)

    subcommands.add_parser("list", help="list the twenty supported Kaikki editions")

    build = subcommands.add_parser("build", help="download and build one monolingual package")
    build.add_argument("language", choices=EDITIONS)
    build.add_argument("--version", default=date.today().isoformat())
    build.add_argument("--dump-date", default="")
    build.add_argument("--work-dir", type=Path, default=Path("dictionary-work"))
    build.add_argument("--input", type=Path)
    build.add_argument("--no-download", action="store_true")
    build.add_argument("--skip-vacuum", action="store_true")
    build.add_argument("--release-tag", default=DEFAULT_RELEASE_TAG)
    build.add_argument("--repository", default=REPOSITORY)

    verify = subcommands.add_parser("verify", help="fully verify one archive and manifest")
    verify.add_argument("manifest", type=Path)
    verify.add_argument("archive", type=Path)

    make_catalog = subcommands.add_parser("catalog", help="combine manifests into the Android catalog")
    make_catalog.add_argument("manifests", type=Path, nargs="+")
    make_catalog.add_argument("--output", type=Path, default=Path("dictionary-work/offline_packs.json"))

    upload = subcommands.add_parser("publish", help="verify and upload processed packages with GitHub CLI")
    upload.add_argument("languages", choices=EDITIONS, nargs="+")
    upload.add_argument("--version", default=date.today().isoformat())
    upload.add_argument("--work-dir", type=Path, default=Path("dictionary-work"))
    upload.add_argument("--release-tag", default=DEFAULT_RELEASE_TAG)
    upload.add_argument("--repository", default=REPOSITORY)
    upload.add_argument("--create-release", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.command == "list":
        for edition in EDITIONS.values():
            print(f"{edition.code:>2}  {edition.flag or '  '} {edition.native_name:<22} {edition.source_url}")
    elif args.command == "build":
        build_pack(args)
    elif args.command == "verify":
        verify_pack(args.manifest, args.archive)
        print("Package verification passed.")
    elif args.command == "catalog":
        catalog(args.manifests, args.output)
    elif args.command == "publish":
        publish(args)


if __name__ == "__main__":
    main()
