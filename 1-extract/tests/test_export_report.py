import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
import zipfile
import zlib

from export_report import export, GENERATION_REPORTS


class PolishDiagnosticsTest(unittest.TestCase):
    def test_export_completed_generation_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            output = root / "review.zip"
            with self.assertRaises(ValueError):
                export(root, output)

            generation = root / "processing/hybrid-generations" / ("a" * 64)
            generation.mkdir(parents=True)
            db_path = generation / "hybrid.sqlite"
            source = {"word": "być", "lang_code": "pl", "pos": "verb"}
            analysis = {"target": "być"}
            ref = {"status": "explicit_dimensions_corroborated"}
            def pack(obj):
                return zlib.compress(json.dumps(obj).encode())
            with sqlite3.connect(db_path) as db:
                db.executescript("""
                    CREATE TABLE meta(key,value);
                    CREATE TABLE title(id,exact_key);
                    CREATE TABLE record(id,title_id,edition,ordinal,pos,payload);
                    CREATE TABLE form_evidence(record_id,ordinal,payload);
                    CREATE TABLE reference_evidence(record_id,ordinal,payload);
                    INSERT INTO meta VALUES ('schema','linguawiki.hybrid-staging.v1');
                    INSERT INTO title VALUES (1,'być');
                """)
                db.execute("INSERT INTO record VALUES (1,1,'en',0,'verb',?)", (pack(source),))
                db.execute("INSERT INTO form_evidence VALUES (1,0,?)", (pack(analysis),))
                db.execute("INSERT INTO reference_evidence VALUES (1,0,?)", (pack(ref),))
            def sha(path):
                return hashlib.sha256(path.read_bytes()).hexdigest()
            for name in GENERATION_REPORTS:
                (generation/name).write_text("{}")
            (generation/"hybrid.json").write_text(json.dumps({
                "bytes":db_path.stat().st_size, "sha256":sha(db_path),
                "integrity":"ok","foreign_key_violations":0,
            }))
            names = (*GENERATION_REPORTS, "hybrid.sqlite")
            checkpoint = generation/"checkpoint.json"
            ledger = {"schema":"linguawiki.hybrid-pipeline-checkpoint.v1",
                      "signature":generation.name,"full_candidate_scope":False,
                      "outputs":{name:sha(generation/name) for name in names}}
            checkpoint.write_text(json.dumps(ledger))
            with self.assertRaises(ValueError):
                export(root,output)
            ledger["full_candidate_scope"] = True
            checkpoint.write_text(json.dumps(ledger))
            (root/"hardware.json").write_text('{"workers":10}')
            (generation/"en.jsonl.gz").write_bytes(b"large source")
            export(root,output)
            with zipfile.ZipFile(output) as z:
                self.assertIsNone(z.testzip())
                self.assertNotIn("generation/hybrid.sqlite",z.namelist())
                self.assertNotIn("generation/en.jsonl.gz",z.namelist())
                self.assertIn("run/hardware.json",z.namelist())
                rows=json.loads(z.read("entry-samples.json"))["titles"]["być"]["records"]
                self.assertEqual(rows[0]["source"],source)
                self.assertEqual(rows[0]["form_evidence"],[{"analysis":analysis,"reference":ref}])
            with self.assertRaises(FileExistsError):
                export(root,output)
            (generation/"forms.json").write_text("corrupt")
            with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                export(root,root/"corrupt.zip")
