import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from contextlib import closing
import gzip
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import zlib

from offline_pack import DDL, FORMAT
from block_storage import Reader, TOKENS, Zstd, build, expand, tokenize, verify
from run_block_storage import compare, layouts, transport


class StorageTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = self.root/"pack.sqlite"
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        self.db.executescript(DDL)
        self.db.executemany("INSERT INTO meta VALUES(?,?)",[("schema",FORMAT),("attribution","Wiktionary")])
        for i,word in enumerate(["BYĆ","być","dwie","dwa","mu","np."],1):
            self.db.execute("INSERT INTO title VALUES(?,?,?)",(i,word,word.casefold()))
            obj = {"senses":[{"definition":word+" "*(13000 if i==3 else 3)}],
                   "forms":[{"form":word,"tags":["feminine","plural"]}]}
            if i==3:
                obj["targets"]=["dwa"]
            payload = zlib.compress(json.dumps(obj,ensure_ascii=False).encode())
            self.db.execute("INSERT INTO entry VALUES(?,?,?,?,?,?,?)",(i,i,"pl",i,"noun",1,payload))
        self.db.commit()

    def test_all_codes_and_utf8(self):
        raw = b"["+b",".join(TOKENS)+b"]"
        self.assertEqual(expand(tokenize(raw)),raw)
        self.assertLess(len(tokenize(raw)),len(raw))
        with self.assertRaises(ValueError):
            tokenize(b"bad\x04")
        with self.assertRaises(ValueError):
            expand(b"\x00")

    def test_oversized_entry_and_integrity(self):
        for binary in (False,True):
            p = self.root/str(binary)
            build(self.db,p,8,binary=binary)
            self.assertEqual(verify(self.db,p),6)
            with closing(sqlite3.connect(p)) as db:
                self.assertGreater(db.execute("SELECT count(*) FROM block").fetchone()[0],1)
                self.assertEqual(Reader(db).lookup("być"),Reader(self.db).lookup("być"))
                db.execute("UPDATE entry SET start=999999 WHERE id=1")
                db.commit()
            with self.assertRaisesRegex(ValueError,"offset"):
                verify(self.db,p)
            with self.assertRaises(FileExistsError):
                build(self.db,p,8)

    def test_metadata_and_grammar_integrity(self):
        p = self.root/"alternate"
        self.db.execute("INSERT INTO paradigm VALUES(1,?)",(b"placeholder",))
        self.db.commit()
        build(self.db,p,32)
        with closing(sqlite3.connect(p)) as db:
            db.execute("DELETE FROM meta WHERE key='attribution'")
            db.commit()
            with self.assertRaisesRegex(ValueError,"provenance"):
                verify(self.db,p)
            db.execute("INSERT INTO meta VALUES('attribution','Wiktionary')")
            db.execute("DELETE FROM paradigm")
            db.commit()
            with self.assertRaisesRegex(ValueError,"paradigm"):
                verify(self.db,p)

    def test_optional_zstd(self):
        self.assertEqual(len(list(layouts(None))),6)
        try:
            codec = Zstd()
        except OSError:
            self.skipTest("System libzstd not installed")
        self.assertEqual(len(list(layouts(codec))),12)
        p = self.root/"packed"
        build(self.db,p,32,codec,True)
        self.assertEqual(verify(self.db,p,codec),6)
        self.assertGreater(transport(p,codec)["zstd_frames_bytes"],0)
        with self.assertRaises(ValueError):
            codec.decompress(b"invalid",10)

    def test_resume_preserves_original_and_detects_damage(self):
        original = self.path.read_bytes()
        audit = self.root/"results"
        with patch("run_block_storage.words",return_value=["dwie","być","np"]), \
             patch("run_block_storage.layouts",return_value=[("zlib",8,False),("zlib",32,True)]):
            report,pack = compare(self.path,audit,None)
            self.assertEqual(len(report["results"]),2)
            self.assertEqual(report["baseline"]["exact_first"],2)
            self.assertEqual(gzip.decompress(pack.with_suffix(".sqlite.gz").read_bytes()),pack.read_bytes())
            with patch("run_block_storage.build",side_effect=AssertionError):
                self.assertEqual(compare(self.path,audit,None),(report,pack))
            pack.write_bytes(b"broken")
            with self.assertRaisesRegex(ValueError,"candidate changed"):
                compare(self.path,audit,None)
        self.assertEqual(self.path.read_bytes(),original)
