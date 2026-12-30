import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import argparse
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import zipfile
import zlib

import run_all as complete
from run_pronunciation_check import audit


class CompleteTests(unittest.TestCase):
    def test_stages_and_partial_report(self):
        for failing in (None, "run_link_paradigms.py", "run_block_storage.py"):
            with self.subTest(failing=failing), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                output = root/"report.zip"
                a = argparse.Namespace(work=root/"work", report=output, gpu="auto",
                    workers=8, downloads=3, chunk_size=400, min_free_gib=20,
                    date=None, sgjp_date=None, skip_system_packages=True, no_zstd=False)
                calls = []
                def launch(cmd, **kwargs):
                    script = Path(cmd[1]).name
                    calls.append(script)
                    if failing == script and script != "run_block_storage.py":
                        return argparse.Namespace(returncode=1)
                    for flag in ("--output", "--report"):
                        if flag in cmd:
                            with zipfile.ZipFile(cmd[cmd.index(flag)+1], "x") as z:
                                z.writestr("result.json", "{}")
                    return argparse.Namespace(returncode=2 if failing == script else 0)
                with patch.object(complete.subprocess, "run", side_effect=launch):
                    code = complete.run(a)
                self.assertEqual(code, 1 if failing == "run_link_paradigms.py" else 2 if failing else 0)
                dst = root/"report-parcial.zip" if code == 1 else output
                with zipfile.ZipFile(dst) as z:
                    self.assertIsNone(z.testzip())
                    state = json.loads(z.read("execucao.json"))
                    self.assertEqual(len(calls), 3 if code == 1 else 6)
                    self.assertEqual(len(z.namelist()), 2 if code == 1 else 6)
                    self.assertEqual(state["status"], "failed" if code == 1 else "review_required" if code == 2 else "completed")
                self.assertTrue((a.work/".complete-run.lock").exists())

    def test_missing_packages_only(self):
        calls = []
        def launch(cmd, **kwargs):
            calls.append(cmd)
            return argparse.Namespace(returncode=1 if cmd[-1] == "python3-venv" else 0,
                stdout="install ok installed")
        with patch.object(complete.shutil, "which", return_value="/usr/bin/mock"), \
                patch.object(complete.os, "geteuid", return_value=1000), \
                patch.object(complete.subprocess, "run", side_effect=launch):
            complete.system_packages(False)
        self.assertEqual(calls[-2], ["sudo", "apt-get", "update"])
        self.assertEqual(calls[-1], ["sudo", "apt-get", "install", "-y", "python3-venv"])


class PronunciationTests(unittest.TestCase):
    def test_coverage(self):
        with sqlite3.connect(":memory:") as db:
            db.executescript("CREATE TABLE title(id,exact_key); CREATE TABLE record(title_id,edition,pos,lexical_senses,payload,ordinal);")
            db.executemany("INSERT INTO title VALUES (?,?)", [(1,"być"), (2,"na pewno"), (3,"stary")])
            values = [
                (1,"pl","verb",1,[{"ipa":"/bɨt͡ɕ/"}]),
                (1,"en","verb",1,[]),
                (2,"pl","phrase",1,[]),
                (3,"pl","adj",1,[{"ipa":"/abc/","tags":["historical"]}]),
            ]
            db.executemany("INSERT INTO record VALUES (?,?,?,?,?,?)", [
                (t,e,p,l,zlib.compress(json.dumps({"sounds":s}).encode()),i)
                for i,(t,e,p,l,s) in enumerate(values)])
            result = audit(db)
        self.assertEqual(result["title_counts"]["all"]["total"], 3)
        self.assertEqual(result["title_counts"]["all"]["with_unmarked_ipa"], 1)
        self.assertEqual(result["title_counts"]["all"]["labelled_only"], 1)
        self.assertEqual(result["title_counts"]["multiword"]["no_ipa"], 1)
        self.assertEqual(result["record_counts"]["all"]["total"], 4)
        self.assertEqual(result["record_counts"]["edition:en"]["other_edition_single_candidate"], 1)


if __name__ == "__main__":
    unittest.main()
