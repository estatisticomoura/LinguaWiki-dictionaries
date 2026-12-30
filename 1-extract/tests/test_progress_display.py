import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

from progress_display import bar, extraction_status, status
from download_and_extract import run_cmd


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value))


def shard(work, index, pages=400, records=450, stamp=900, complete=True, status=None):
    stem = work / "shards" / f"{index:06d}"
    meta = stem.with_suffix(".json")
    write(meta, {"page_count":pages,"records":records,"status":status or {"ok":pages}})
    stem.with_suffix(".jsonl.gz").touch()
    if complete:
        stem.with_suffix(".diagnostics.jsonl.gz").touch()
    os.utime(meta, (stamp, stamp))


class ProgressTest(unittest.TestCase):
    def test_out_of_order_and_incomplete_lots(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            write(work/"prepare.json", {"candidate_count":1401})
            shard(work, 3, pages=201, records=210, stamp=890)
            shard(work, 1, stamp=850)
            shard(work, 0, stamp=820, status={"ok":399,"exception":1})
            shard(work, 2, complete=False)
            shard(work, 5)
            change = extraction_status(work, 400, now=1000)
            self.assertEqual(change["shards"],3)
            self.assertEqual(change["total_shards"],4)
            self.assertEqual(change["pages"],1001)
            self.assertEqual(change["records"],1110)
            self.assertEqual(change["failures"],1)
            self.assertGreater(change["eta"],0)
            self.assertIsNone(extraction_status(work,400,now=1400)["eta"])
            self.assertIn("99.9%",bar(1376000,1376010))

    def test_edition_and_postprocessing_markers(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            p = work/"processing"
            pl = p/"pl-prepared"
            en = p/"en-repair/augmented/prepared"
            write(pl/"prepare.json",{"candidate_count":400})
            write(en/"prepare.json",{"candidate_count":800})
            shard(pl,0)
            shard(en,1)
            self.assertIn("Extração EN",status(work,400,1000))
            self.assertIn("50.0%",status(work,400,1000))
            shard(en,0)
            self.assertIn("Extração 100%",status(work,400,1000))
            stage = p/"hybrid-generations/.hybrid-temp"
            write(stage/"forms.json",{})
            self.assertIn("SGJP",status(work,400,1000))
            write(stage/"dependencies.json",{})
            self.assertIn("SQLite",status(work,400,1000))
            stage.rename(stage.with_name("complete"))
            write(stage.with_name("complete")/"checkpoint.json",{"full_candidate_scope":True})
            self.assertIn("Geração integral concluída",status(work,400,1000))

    def test_launcher_keeps_raw_shard_logs(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"processing.log"
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                run_cmd([sys.executable,"-c","print('Shard 2: 400 pages, 450 records');print('warning')"],
                        log_path=path,hide_shards=True)
            self.assertIn("warning",stdout.getvalue())
            self.assertNotIn("Shard 2:",stdout.getvalue())
            self.assertIn("Shard 2:",path.read_text())


if __name__=="__main__":
    unittest.main()
