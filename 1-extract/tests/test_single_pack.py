from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "1-extract"
sys.path.insert(0, str(TOOLS))

from build_from_kaikki import EDITIONS, verify_pack  # noqa: E402


class DictionaryPipelineTest(unittest.TestCase):
    def test_catalog_has_exactly_twenty_non_simple_editions(self) -> None:
        self.assertEqual(20, len(EDITIONS))
        self.assertNotIn("simple", EDITIONS)
        self.assertIn("vi", EDITIONS)
        self.assertNotIn("ar", EDITIONS)

    def test_source_urls_match_the_current_kaikki_download_layout(self) -> None:
        self.assertEqual(
            "https://kaikki.org/dictionary/raw-wiktextract-data.jsonl.gz",
            EDITIONS["en"].source_url,
        )
        self.assertEqual(
            "https://kaikki.org/dictionary/downloads/pl/pl-extract.jsonl.gz",
            EDITIONS["pl"].source_url,
        )
        self.assertEqual(
            "https://kaikki.org/dictionary/downloads/pt/pt-extract.jsonl.gz",
            EDITIONS["pt"].source_url,
        )

    def test_fixture_preserves_senses_translations_pronunciations_and_forms(self) -> None:
        fixture = TOOLS / "tests" / "fixtures" / "sample-en.jsonl"
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory)
            database = target / "sample.sqlite"
            archive = target / "sample.sqlite.gz"
            manifest = target / "sample.json"
            subprocess.run(
                [
                    sys.executable,
                    str(TOOLS / "build_single_pack.py"),
                    str(fixture),
                    str(database),
                    "--edition",
                    "en",
                    "--language",
                    "en",
                    "--definition-language",
                    "en",
                    "--pack-id",
                    "en-en",
                    "--version",
                    "fixture",
                    "--display-name",
                    "English",
                    "--gzip-output",
                    str(archive),
                    "--manifest",
                    str(manifest),
                    "--download-url",
                    "https://example.invalid/sample.sqlite.gz",
                ],
                check=True,
                stdout=subprocess.DEVNULL,
            )

            verify_pack(manifest, archive)
            data = json.loads(manifest.read_text(encoding="utf-8"))
            self.assertEqual(4, data["entryCount"])
            self.assertEqual(5, data["senseCount"])
            self.assertEqual(3, data["translationCount"])

            db = sqlite3.connect(database)
            try:
                self.assertEqual(
                    [(1, "correr"), (2, "administrar"), (2, "gerir")],
                    list(db.execute("SELECT sense_order, term FROM translations ORDER BY sense_order, term")),
                )
                self.assertEqual(2, db.execute("SELECT COUNT(*) FROM pronunciations").fetchone()[0])
                self.assertEqual(
                    (2, 2),
                    db.execute(
                        "SELECT COUNT(*), COUNT(DISTINCT stable_id) FROM entries WHERE lemma='bank'"
                    ).fetchone(),
                )
                self.assertEqual(
                    ("run", '["form-of","past"]'),
                    db.execute(
                        "SELECT e.lemma, f.tags_json FROM forms f JOIN entries e ON e.id=f.entry_id WHERE f.surface_key='ran'"
                    ).fetchone(),
                )
                self.assertEqual(
                    [("simple past of run",)],
                    db.execute(
                        "SELECT s.definition FROM senses s JOIN entries e ON e.id=s.entry_id WHERE e.lemma='ran'"
                    ).fetchall(),
                )
            finally:
                db.close()


if __name__ == "__main__":
    unittest.main()
