from contextlib import closing
import gzip
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from polish_progress import Panel, CounterProgress, compressed_lines, extraction_line, track
from polish_progress_compat import previous
from polish_reference_paradigms import build_reference
from polish_sgjp_coverage import measure


class TTY(io.StringIO):
    def isatty(self):
        return True


class ProgressAndCoverage(unittest.TestCase):
    def test_three_rows_repaint_and_clean_log(self):
        state = dict(shards=2920,total_shards=3441,pages=1168000,total=1376010,
                     records=1221000,failures=0,eta=300)
        rows = extraction_line("Extração EN",state)
        self.assertEqual(len(rows.splitlines()),3)
        self.assertIn("2.920/3.441 lotes",rows)
        with patch.dict("os.environ",TERM="xterm"):
            out=TTY()
            panel=Panel(out)
            panel.draw(rows)
            panel.draw(rows)
            panel.close()
            self.assertEqual(out.getvalue().count("\x1b[2A"),1)
            self.assertEqual(out.getvalue().count("\x1b[2K"),6)
            plain=io.StringIO()
            panel=Panel(plain)
            panel.draw(rows)
            panel.draw(rows)
            panel.close()
            self.assertNotIn("\x1b",plain.getvalue())
            self.assertEqual(len(plain.getvalue().splitlines()),1)

    def test_eta_and_no_early_completion(self):
        with patch("polish_progress.time.monotonic",side_effect=[0,0,10,20]),patch("polish_progress.emit") as emit:
            count=CounterProgress("Auditoria",100,"títulos")
            count.update(25)
            self.assertIn("30s",emit.call_args.args[0])
            self.assertIn("25.0%",emit.call_args.args[0])
            count.update(100)
            self.assertIn("Etapa concluída",emit.call_args.args[0])

    def test_atomic_progress_and_gzip(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"progress.txt"
            with patch("polish_progress._path",str(p)):
                self.assertEqual(list(track(range(20),"Teste",20)),list(range(20)))
                self.assertIn("100.0%",p.read_text())
                src=p.with_suffix(".gz")
                src.write_bytes(gzip.compress("ż\n".encode())+gzip.compress("ó\n".encode()))
                self.assertEqual(list(compressed_lines(src,"Teste")),["ż\n","ó\n"])
                self.assertIn("bytes comprimidos",p.read_text())
                self.assertFalse(p.with_suffix(".partial").exists())

    def test_changed_implementation_is_not_a_cache_hit(self):
        changed={"audit_direct_transclusions.py":"arbitrary-other-version"}
        self.assertEqual(previous(changed),changed)

    def test_sgjp_distinct_exact_keys_and_missing_definitions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            sg=root/"words.gz"
            with gzip.open(sg,"wt") as out:
                out.write("#!DICT-ID pl.sgjp.fixture\n#<COPYRIGHT>\nTest\n#</COPYRIGHT>\n")
                for word in ("żar:A","żar:B","Żar","pies","dom","kot"):
                    out.write(f"{word.split(':')[0]}\t{word}\tsubst:sg:nom:m1\n")
            index=root/"reference.sqlite"
            build_reference(sg,index)
            db=root/"hybrid.sqlite"
            with closing(sqlite3.connect(db)) as c:
                c.executescript("""
                    CREATE TABLE meta(key,value);
                    INSERT INTO meta VALUES ('schema','linguawiki.hybrid-staging.v1');
                    CREATE TABLE title(id,exact_key);
                    INSERT INTO title VALUES (1,'żar'),(2,'pies'),(3,'dom'),(4,'kot'),(5,'zar');
                    CREATE TABLE record(title_id,edition,lexical_senses);
                    INSERT INTO record VALUES (1,'pl',1),(1,'en',1),(2,'en',0),(3,'pl',2),(4,'en',1),(5,'en',2);
                """)
            r=measure(index,db)
            self.assertEqual(r["sgjp_lexeme_ids"],6)
            self.assertEqual(r["sgjp_distinct_spellings"],5)
            self.assertEqual(list(r["spellings"].values()),[1,1,1,1,1])
