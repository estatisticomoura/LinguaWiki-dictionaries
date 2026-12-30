#!/usr/bin/env python3
"""Build a compact LinguaWiki SQLite package from Wiktextract JSONL.

Only entries in the selected headword language are retained. Inflected
headwords keep their own glosses, and form-to-lemma links remain searchable.
The resulting database is read-only on Android.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import shutil
import sqlite3
import sys
import time
import unicodedata
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable, Iterator


SCHEMA_VERSION = 2
DEFAULT_SOURCE_URL = "https://kaikki.org/dictionary/raw-wiktextract-data.jsonl.gz"
DATA_LICENSE = "CC BY-SA 4.0"
DATA_LICENSE_URL = "https://creativecommons.org/licenses/by-sa/4.0/"
WIKTIONARY_URL = "https://www.wiktionary.org/"
TRANSFORMATION_NOTICE = (
    "Records in the selected headword language were selected from the Wiktextract extraction; "
    "fields normalized and reorganized into SQLite; inflected headword glosses "
    "and form-to-lemma indexes preserved; package compressed by LinguaWiki."
)

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--edition", default="pt")
    parser.add_argument("--language", default="pt")
    parser.add_argument("--definition-language", default="pt")
    parser.add_argument("--pack-id", default="pt-pt")
    parser.add_argument("--version", default="2026-09-20")
    parser.add_argument("--dump-date", default="")
    parser.add_argument("--display-name", default="Português")
    parser.add_argument("--wiktionary-url", default=WIKTIONARY_URL)
    parser.add_argument("--attribution", default="Wiktionary contributors")
    parser.add_argument("--source-url", default=DEFAULT_SOURCE_URL)
    parser.add_argument("--source-sha256", default="")
    parser.add_argument("--direct-experiment", action="store_true", help="Mark a local XML candidate as experimental; no publication URL")
    parser.add_argument("--gzip-output", type=Path)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--download-url", default="")
    parser.add_argument("--report-every", type=int, default=50_000)
    parser.add_argument("--skip-vacuum", action="store_true")
    parser.add_argument("--morphology-report", type=Path, help="Experimental Polish enrichment report")
    return parser.parse_args()


def canonical(value: str) -> str:
    return unicodedata.normalize("NFC", " ".join(value.strip().split())).casefold()


def folded(value: str) -> str:
    value = (
        canonical(value)
        .replace("ł", "l")
        .replace("đ", "d")
        .replace("ß", "ss")
        .replace("æ", "ae")
        .replace("œ", "oe")
    )
    return "".join(
        char
        for char in unicodedata.normalize("NFD", value)
        if unicodedata.category(char) != "Mn"
    )


def open_jsonl(path: Path) -> Iterable[str]:
    if path.suffix == ".gz":
        return gzip.open(path, "rt", encoding="utf-8")
    return path.open("r", encoding="utf-8")


def records(path: Path, language: str) -> Iterator[dict[str, Any]]:
    with open_jsonl(path) as source:
        for line_number, line in enumerate(source, 1):
            try:
                record = json.loads(line)
            except json.JSONDecodeError as error:
                raise ValueError(f"Invalid JSON on line {line_number}: {error}") from error
            if record.get("lang_code") == language:
                yield record


def is_form_sense(sense: dict[str, Any]) -> bool:
    return bool(sense.get("form_of")) or "form-of" in (sense.get("tags") or [])


def real_senses(record: dict[str, Any]) -> list[tuple[int, dict[str, Any]]]:
    record_tags = record.get("tags") or []
    all_senses = record.get("senses") or []
    if "form-of" in record_tags or (all_senses and all(is_form_sense(sense) for sense in all_senses)):
        return []
    return [
        (index, sense)
        for index, sense in enumerate(record.get("senses") or [], 1)
        if not is_form_sense(sense) and sense.get("glosses")
    ]


def compact_text(value: Any) -> str:
    return " ".join(str(value or "").strip().split())


def sense_definition(sense: dict[str, Any]) -> str:
    return "; ".join(
        text for text in (compact_text(item) for item in sense.get("glosses") or []) if text
    )


def examples_json(sense: dict[str, Any]) -> str | None:
    examples: list[str] = []
    seen: set[str] = set()
    for item in sense.get("examples") or []:
        text = compact_text(item.get("text"))
        if text and text not in seen:
            seen.add(text)
            examples.append(text)
    return json.dumps(examples, ensure_ascii=False, separators=(",", ":")) if examples else None


def pronunciations(record: dict[str, Any]) -> list[tuple[str, list[str]]]:
    output: list[tuple[str, list[str]]] = []
    seen: set[tuple[str, tuple[str, ...]]] = set()
    for sound in record.get("sounds") or []:
        ipa = compact_text(sound.get("ipa"))
        tags = {str(tag).casefold() for tag in (sound.get("tags") or [])}
        raw_tags = {str(tag).casefold() for tag in (sound.get("raw_tags") or [])}
        if ipa and not any("sampa" in tag for tag in tags | raw_tags):
            labels = [compact_text(x) for x in [*(sound.get("tags") or []), *(sound.get("raw_tags") or [])] if compact_text(x) and "sampa" not in compact_text(x).casefold()]
            key = (ipa, tuple(labels))
            if key not in seen:
                seen.add(key)
                output.append((ipa, labels))
    return output


def json_array(values: Iterable[Any]) -> str:
    return json.dumps(list(values), ensure_ascii=False, separators=(",", ":"))


def grammatical_features(record: dict[str, Any]) -> list[str]:
    ignored = {"canonical", "table-tags", "romanization", "form-of"}
    return list(dict.fromkeys(compact_text(x) for x in [*(record.get("tags") or []), *(record.get("raw_tags") or [])] if compact_text(x) and compact_text(x) not in ignored))


def normalized_words(value: str) -> set[str]:
    words: set[str] = set()
    for raw in folded(value).replace("/", " ").replace(";", " ").split():
        word = raw.strip(".,:()[]{}!?")
        if len(word) > 3 and word.endswith("s"):
            word = word[:-1]
        if word:
            words.add(word)
    return words


def match_translation_sense(translation: dict[str, Any], sense_ids: dict[int, int], definitions: dict[int, str]) -> tuple[int | None, int | None, str | None]:
    raw = translation.get("sense_index")
    try:
        source_index = int(raw) if raw is not None else 0
    except (TypeError, ValueError):
        source_index = 0
    if source_index in sense_ids:
        return sense_ids[source_index], list(sense_ids).index(source_index) + 1, None
    label = compact_text(translation.get("sense")) or None
    if not label:
        return None, None, None
    needle = folded(label)
    label_words = normalized_words(label)
    candidates: list[tuple[float, int, int]] = []
    for order, (source_index, definition) in enumerate(definitions.items(), 1):
        haystack = folded(definition)
        score = 1.0 if needle == haystack or needle in haystack or haystack in needle else len(label_words & normalized_words(definition)) / max(1, len(label_words))
        if score >= 0.6:
            candidates.append((score, order, source_index))
    if candidates:
        _, order, source_index = max(candidates)
        return sense_ids.get(source_index), order, label
    return None, None, label


def etymology(record: dict[str, Any]) -> str | None:
    values = list(record.get("etymology_texts") or [])
    if record.get("etymology_text"):
        values.insert(0, record["etymology_text"])
    texts = [compact_text(text).lstrip(":") for text in values]
    texts = [text for text in texts if text]
    return "\n\n".join(dict.fromkeys(texts)) if texts else None


def tag_label(tags: list[Any], raw_tags: list[Any] | None = None) -> str:
    output: list[str] = []
    # Raw tags normally use the source edition's own terminology. Prefer them
    # for display, while keeping normalized tags separately for app-side
    # grouping and localization.
    for tag in [*(raw_tags or []), *(tags or [])]:
        value = compact_text(tag)
        if not value or value in {"canonical", "table-tags", "romanization", "form-of"}:
            continue
        label = value.replace("-", " ")
        if label not in output:
            output.append(label)
    return ", ".join(output)[:600]


def translations(record: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """Yield every translation and retain a usable sense hint.

    Most editions place translations on the entry. Some parsers attach them to
    individual senses. Supporting both prevents later senses from silently
    losing their translation tables.
    """
    seen: set[str] = set()
    for translation in record.get("translations") or []:
        key = json.dumps(translation, ensure_ascii=False, sort_keys=True)
        if key not in seen:
            seen.add(key)
            yield translation
    for source_index, sense in enumerate(record.get("senses") or [], 1):
        for original in sense.get("translations") or []:
            translation = dict(original)
            translation.setdefault("sense_index", source_index)
            translation.setdefault("sense", sense_definition(sense))
            key = json.dumps(translation, ensure_ascii=False, sort_keys=True)
            if key not in seen:
                seen.add(key)
                yield translation


def stable_id(edition: str, language: str, lemma: str, pos: str, homograph: str) -> str:
    source = "\x1f".join([edition, language, canonical(lemma), pos, homograph])
    return hashlib.sha1(source.encode("utf-8")).hexdigest()[:24]


def file_checksum(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def create_schema(db: sqlite3.Connection) -> None:
    db.executescript(
        """
        PRAGMA page_size=4096;
        PRAGMA journal_mode=OFF;
        PRAGMA synchronous=OFF;
        PRAGMA temp_store=MEMORY;

        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
        CREATE TABLE entries (
            id INTEGER PRIMARY KEY,
            stable_id TEXT NOT NULL UNIQUE,
            lemma TEXT NOT NULL,
            lemma_key TEXT NOT NULL,
            folded_key TEXT NOT NULL,
            part_of_speech TEXT NOT NULL,
            ipa TEXT,
            etymology TEXT,
            inflection_kind TEXT,
            grammatical_features_json TEXT NOT NULL DEFAULT '[]',
            content_score INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE pronunciations (id INTEGER PRIMARY KEY, entry_id INTEGER NOT NULL, ipa TEXT NOT NULL, labels_json TEXT NOT NULL, UNIQUE(entry_id, ipa, labels_json));
        CREATE TABLE senses (
            id INTEGER PRIMARY KEY,
            entry_id INTEGER NOT NULL,
            sense_order INTEGER NOT NULL,
            definition TEXT NOT NULL,
            examples_json TEXT
        );
        CREATE TABLE translations (
            id INTEGER PRIMARY KEY,
            entry_id INTEGER NOT NULL,
            sense_id INTEGER,
            sense_order INTEGER,
            sense_label TEXT,
            language_code TEXT NOT NULL,
            language_name TEXT NOT NULL,
            term TEXT NOT NULL,
            tags_json TEXT NOT NULL
        );
        CREATE TABLE forms (
            id INTEGER PRIMARY KEY,
            entry_id INTEGER NOT NULL,
            surface TEXT NOT NULL,
            surface_key TEXT NOT NULL,
            folded_key TEXT NOT NULL,
            label TEXT NOT NULL,
            tags_json TEXT NOT NULL,
            raw_tags_json TEXT NOT NULL,
            UNIQUE(entry_id, surface_key, tags_json, raw_tags_json)
        );
        """
    )


def insert_meta(db: sqlite3.Connection, values: dict[str, str]) -> None:
    db.executemany("INSERT INTO meta(key, value) VALUES (?, ?)", values.items())


def insert_form(
    db: sqlite3.Connection,
    entry_id: int,
    surface: str,
    label: str,
    tags: list[Any] | None = None,
    raw_tags: list[Any] | None = None,
) -> bool:
    surface = compact_text(surface)
    if surface in {"", "-", "–", "—"} or {"table-tags", "inflection-template"}.intersection(tags or []):
        return False
    cursor = db.execute(
        """
        INSERT OR IGNORE INTO forms(entry_id, surface, surface_key, folded_key, label, tags_json, raw_tags_json)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (entry_id, surface, canonical(surface), folded(surface), label[:600], json_array(tags or []), json_array(raw_tags or [])),
    )
    return cursor.rowcount > 0


def build(args: argparse.Namespace) -> dict[str, Any]:
    started = time.time()
    morphology_path = getattr(args, "morphology_report", None)
    morphology = None
    attribution = args.attribution
    changes = TRANSFORMATION_NOTICE
    direct = getattr(args, "direct_experiment", False)
    if direct:
        if args.download_url or (args.edition, args.language, args.definition_language) != ("pl", "pl", "pl"):
            raise ValueError("Direct XML build must be Polish monolingual, experimental, and without a publication URL")
        changes += " Local XML extraction experiment; not approved for distribution."
    if morphology_path:
        if (args.edition, args.language, args.definition_language) != ("pl", "pl", "pl"):
            raise ValueError("Polish enrichment requires a pl-pl monolingual package")
        morphology = json.loads(morphology_path.read_text(encoding="utf-8"))
        if (morphology.get("prototype") not in (1, 2, 3, 4) or morphology.get("release_ready") is not False
                or morphology.get("primary", {}).get("edition") != "plwiktionary"
                or morphology.get("secondary", {}).get("edition") != "enwiktionary"
                or morphology.get("output_sha256") != file_checksum(args.input)):
            raise ValueError("Morphology report does not match the input")
        if direct:
            lineage = morphology.get("direct_sources", {})
            if (lineage.get("schema") != "linguawiki.direct-source-experiment.v1"
                    or not isinstance(lineage.get("sample_only"), bool)
                    or (lineage.get("sample_only") is False and any(
                        lineage.get(side, {}).get("sample_only") is not False
                        or lineage.get(side, {}).get("extraction", {}).get("scope") != "full_candidate"
                        or lineage.get(side, {}).get("extraction", {}).get("complete") is not True
                        for side in ("primary", "secondary")))
                    or lineage.get("primary", {}).get("extract_sha256") != morphology["primary"]["sha256"]
                    or lineage.get("secondary", {}).get("extract_sha256") != morphology["secondary"]["sha256"]
                    or lineage.get("sgjp_sha256") != morphology.get("sgjp", {}).get("sha256")
                    or not lineage.get("primary", {}).get("sample_manifest", {}).get("source_sha256")):
                raise ValueError("Direct morphology package requires verified XML lineage")
        elif morphology.get("direct_sources"):
            raise ValueError("Direct morphology report requires --direct-experiment")
        attribution = "Polish Wiktionary contributors; supplementary grammar from English Wiktionary contributors"
        changes += (" Experimental Polish morphology reconciliation using Polish and English "
                    "Wiktionary extracts; not approved for distribution.")
        if morphology.get("prototype")==4:
            sg=morphology.get("sgjp",{})
            if sg.get("license")!="BSD-2-Clause" or not sg.get("copyright_notice") or not sg.get("sha256"):
                raise ValueError("Stage 5 requires explicit SGJP source and license notice")
            attribution += "; SGJP morphological data (BSD-2-Clause; see source notice)"
            changes += " Supplementary SGJP morphological evidence; original license notice preserved."
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.output.exists():
        args.output.unlink()

    source_sha256 = morphology["primary"]["sha256"] if morphology else (args.source_sha256 or file_checksum(args.input))
    if direct and morphology:
        source_sha256 = morphology["direct_sources"]["primary"]["sample_manifest"]["source_sha256"]
    db = sqlite3.connect(args.output)
    create_schema(db)
    insert_meta(
        db,
        {
            "schema_version": str(SCHEMA_VERSION),
            "pack_id": args.pack_id,
            "version": args.version,
            "edition": args.edition,
            "language": args.language,
            "definition_language": args.definition_language,
            "source_url": args.source_url,
            "source_sha256": source_sha256,
            "license": DATA_LICENSE,
            "license_url": DATA_LICENSE_URL,
            "attribution": f"{attribution}; extracted with Wiktextract ({args.dump_date or args.version})",
            "attribution_url": args.wiktionary_url,
            "changes": changes,
        },
    )
    if direct:
        insert_meta(db, {"experimental_direct": "true", "release_ready": "false"})
    if morphology:
        insert_meta(db, {"experimental_morphology": "true",
                         "morphology_report": json.dumps(morphology, ensure_ascii=False)})
    db.commit()

    lemma_entries: dict[str, list[tuple[int, str]]] = defaultdict(list)
    occurrence: dict[tuple[str, str, bool], int] = defaultdict(int)
    counts: defaultdict[str, int] = defaultdict(int)

    db.execute("BEGIN")
    for record_index, record in enumerate(records(args.input, args.language), 1):
        senses = [
            (index, sense)
            for index, sense in enumerate(record.get("senses") or [], 1)
            if sense_definition(sense)
        ]
        if not senses:
            continue
        form_only = not real_senses(record)
        if form_only:
            counts["form_entries"] += 1

        lemma = compact_text(record.get("word"))
        pos = compact_text(record.get("pos")) or "other"
        if not lemma:
            continue
        lemma_key = canonical(lemma)
        occurrence_key = (lemma_key, pos, form_only)
        occurrence[occurrence_key] += 1
        # Wiktextract can emit more than one record for the same lemma, part of
        # speech, and etymology number (notably in the English edition).  Keep
        # the source etymology group while adding the deterministic occurrence
        # within this lemma/POS pair so every preserved homograph is unique.
        source_homograph = compact_text(record.get("etymology_number")) or "0"
        homograph = f"{source_homograph}:{occurrence[occurrence_key]}"
        if form_only:
            homograph = f"form:{homograph}"
        external_id = stable_id(args.edition, args.language, lemma, pos, homograph)
        record_forms = record.get("forms") or []
        inflection_kind = None
        if record_forms:
            inflection_kind = "conjugation" if pos == "verb" else "declension"

        all_pronunciations = pronunciations(record)
        cursor = db.execute(
            """
            INSERT INTO entries(
                stable_id, lemma, lemma_key, folded_key, part_of_speech,
                ipa, etymology, inflection_kind, grammatical_features_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                external_id,
                lemma,
                lemma_key,
                folded(lemma),
                pos,
                all_pronunciations[0][0] if all_pronunciations else None,
                etymology(record),
                inflection_kind,
                json_array(grammatical_features(record)),
            ),
        )
        entry_id = int(cursor.lastrowid)
        if not form_only:
            lemma_entries[lemma_key].append((entry_id, pos))
        counts["entries"] += 1
        for ipa, labels in all_pronunciations:
            db.execute("INSERT OR IGNORE INTO pronunciations(entry_id, ipa, labels_json) VALUES (?, ?, ?)", (entry_id, ipa, json_array(labels)))

        sense_ids: dict[int, int] = {}
        sense_definitions: dict[int, str] = {}
        for output_order, (source_index, sense) in enumerate(senses, 1):
            definition = sense_definition(sense)
            if not definition:
                continue
            sense_cursor = db.execute(
                """
                INSERT INTO senses(entry_id, sense_order, definition, examples_json)
                VALUES (?, ?, ?, ?)
                """,
                (entry_id, output_order, definition, examples_json(sense)),
            )
            sense_ids[source_index] = int(sense_cursor.lastrowid)
            sense_definitions[source_index] = definition
            counts["senses"] += 1

        for translation in translations(record):
            term = compact_text(translation.get("word"))
            language = compact_text(translation.get("lang_code"))
            language_name = compact_text(translation.get("lang")) or language
            if not term or not language:
                continue
            sense_id, sense_order, sense_label = match_translation_sense(translation, sense_ids, sense_definitions)
            db.execute(
                "INSERT INTO translations(entry_id, sense_id, sense_order, sense_label, language_code, language_name, term, tags_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (entry_id, sense_id, sense_order, sense_label, language, language_name, term, json_array([*(translation.get("tags") or []), *(translation.get("raw_tags") or [])])),
            )
            counts["translations"] += 1

        for form in record_forms:
            tags = form.get("tags") or []
            raw_tags = form.get("raw_tags") or []
            label = tag_label(tags, raw_tags)
            for surface in compact_text(form.get("form")).split(" / "):
                if insert_form(db, entry_id, surface, label, tags, raw_tags):
                    counts["forms_from_lemmas"] += 1

        if record_index % args.report_every == 0:
            print(
                f"pass 1: {record_index:,} selected-language records; {counts['entries']:,} entries",
                file=sys.stderr,
            )
    db.commit()

    db.execute("BEGIN")
    for record_index, record in enumerate(records(args.input, args.language), 1):
        surface = compact_text(record.get("word"))
        if not surface:
            continue
        source_pos = compact_text(record.get("pos"))
        for sense in record.get("senses") or []:
            targets = sense.get("form_of") or []
            if not targets:
                continue
            tags = list(dict.fromkeys([*(record.get("tags") or []), *(sense.get("tags") or [])]))
            raw_tags = list(dict.fromkeys([*(record.get("raw_tags") or []), *(sense.get("raw_tags") or [])]))
            label = tag_label(tags, raw_tags)
            for target in targets:
                lemma = compact_text(target.get("word"))
                if canonical(lemma) == canonical(surface):
                    continue
                candidates = lemma_entries.get(canonical(lemma), [])
                preferred = [candidate for candidate in candidates if candidate[1] == source_pos]
                for entry_id, _ in (preferred if source_pos not in {"", "form"} else candidates):
                    if insert_form(db, entry_id, surface, label, tags, raw_tags):
                        counts["forms_from_records"] += 1
        if record_index % args.report_every == 0:
            print(
                f"pass 2: {record_index:,} selected-language records; {counts['forms_from_records']:,} form links",
                file=sys.stderr,
            )
    db.commit()

    print("creating indexes and compacting database", file=sys.stderr)
    db.executescript(
        """
        CREATE INDEX entries_lemma ON entries(lemma_key);
        CREATE INDEX entries_folded ON entries(folded_key);
        CREATE INDEX forms_surface ON forms(surface_key);
        CREATE INDEX forms_folded ON forms(folded_key);
        CREATE INDEX forms_entry ON forms(entry_id);
        CREATE INDEX senses_entry ON senses(entry_id, sense_order);
        CREATE INDEX translations_sense ON translations(sense_id);
        CREATE INDEX translations_entry ON translations(entry_id);
        CREATE INDEX pronunciations_entry ON pronunciations(entry_id);
        ANALYZE;
        """
    )
    db.execute("""UPDATE entries SET content_score =
        (SELECT COUNT(*) * 10000 FROM senses WHERE senses.entry_id=entries.id) +
        (SELECT COUNT(*) * 100 FROM translations WHERE translations.entry_id=entries.id) +
        (SELECT COUNT(*) FROM forms WHERE forms.entry_id=entries.id)""")
    db.commit()
    if not args.skip_vacuum:
        db.execute("VACUUM")
    for table in ("entries", "senses", "translations", "forms"):
        counts[table] = int(db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
    assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    db.close()

    sqlite_sha256 = file_checksum(args.output)
    gzip_path = args.gzip_output
    if gzip_path:
        gzip_path.parent.mkdir(parents=True, exist_ok=True)
        if gzip_path.exists():
            gzip_path.unlink()
        with args.output.open("rb") as source, gzip_path.open("wb") as compressed_file:
            with gzip.GzipFile(
                filename="",
                mode="wb",
                fileobj=compressed_file,
                compresslevel=9,
                mtime=0,
            ) as destination:
                shutil.copyfileobj(source, destination, length=1024 * 1024)

    manifest = {
        "schemaVersion": SCHEMA_VERSION,
        "packId": args.pack_id,
        "version": args.version,
        "headwordLanguage": args.language,
        "definitionLanguage": args.definition_language,
        "primaryEdition": args.edition,
        "displayName": args.display_name,
        "downloadBytes": gzip_path.stat().st_size if gzip_path else None,
        "installedBytes": args.output.stat().st_size,
        "entryCount": counts["entries"],
        "senseCount": counts["senses"],
        "translationCount": counts["translations"],
        "formCount": counts["forms"],
        "sha256": file_checksum(gzip_path) if gzip_path else sqlite_sha256,
        "sqliteSha256": sqlite_sha256,
        "url": args.download_url,
        "source": {
            "name": "Wiktionary",
            "edition": args.edition,
            "dumpDate": args.dump_date or args.version,
            "url": args.source_url,
            "sha256": source_sha256,
        },
        "licenses": [DATA_LICENSE],
        "licenseUrls": [DATA_LICENSE_URL],
        "attribution": f"{attribution}; extraction by " + ("local Wiktextract" if direct else "Wiktextract/Kaikki.org"),
        "attributionUrl": args.wiktionary_url,
        "changes": changes,
    }
    if direct:
        manifest["experimentalDirect"] = True
        manifest["releaseReady"] = False
    if morphology:
        manifest["experimentalMorphology"] = morphology
        manifest["source"]["name"] = "Polish Wiktionary; supplemented from English Wiktionary"
        manifest["source"]["supplementaryAttributionUrl"] = "https://en.wiktionary.org/"
        if morphology.get("prototype")==4:
            manifest["licenses"].append("BSD-2-Clause")
            manifest["licenseUrls"].append(morphology["sgjp"]["license_url"])
            manifest["source"]["sgjp"] = morphology["sgjp"]
    if args.manifest:
        args.manifest.parent.mkdir(parents=True, exist_ok=True)
        args.manifest.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    return {
        **manifest,
        "elapsedSeconds": round(time.time() - started, 2),
        "inflectedHeadwordsPreserved": counts["form_entries"],
        "formsFromLemmaTables": counts["forms_from_lemmas"],
        "formsFromFormRecords": counts["forms_from_records"],
    }


def main() -> None:
    report = build(parse_args())
    json.dump(report, sys.stdout, ensure_ascii=False, indent=2)
    print()


if __name__ == "__main__":
    main()
