import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import bz2
import gzip
import hashlib
import http.server
import importlib.util
import sys
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
import urllib.request
from unittest.mock import patch

from download_and_extract import (
    download, parse_sha1s, plan_edition, choose_workers, validate_sgjp,
    resolve_plan, write_json, digest, lock, prepare_brown,
)
from sgjp_match_pl import ExactMatcher, insert_batch


class DownloadTests(unittest.TestCase):
    def setUp(self):
        self.data=b"verified XML data"*8192
        payload=self.data
        self.ranges=[]
        ranges=self.ranges
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                header=self.headers.get("Range")
                ranges.append(header)
                if header and self.path!="/ignore":
                    offset=int(header.split("=")[1].strip("-"))
                    body=payload[offset:]
                    self.send_response(206)
                    self.send_header("Content-Range",f"bytes {offset}-{len(payload)-1}/{len(payload)}")
                else:
                    body=payload
                    self.send_response(200)
                self.send_header("Content-Length",str(len(body)))
                self.end_headers();self.wfile.write(body)
            def log_message(self,*args):pass
        self.server=http.server.ThreadingHTTPServer(("127.0.0.1",0),Handler)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()
        self.url=f"http://127.0.0.1:{self.server.server_port}"
        self.sha=hashlib.sha256(self.data).hexdigest()

    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join()

    def test_resume_and_reuse(self):
        with tempfile.TemporaryDirectory() as d:
            target=Path(d)/"x"
            (Path(d)/"x.part").write_bytes(self.data[:1000])
            download([self.url],target,expected=self.sha,size=len(self.data))
            self.assertEqual(target.read_bytes(),self.data)
            self.assertEqual(self.ranges,["bytes=1000-"])
            download([self.url],target,expected=self.sha,size=len(self.data))
            self.assertEqual(len(self.ranges),1)

    def test_server_ignores_range(self):
        with tempfile.TemporaryDirectory() as d:
            target=Path(d)/"x"
            (Path(d)/"x.part").write_bytes(self.data[:1000])
            download([self.url+"/ignore"],target,expected=self.sha,size=len(self.data))
            self.assertEqual(target.read_bytes(),self.data)

    def test_corruption_not_published(self):
        with tempfile.TemporaryDirectory() as d:
            target=Path(d)/"x"
            with self.assertRaises(RuntimeError):
                download([self.url],target,expected="0"*64,size=len(self.data),attempts=1)
            self.assertFalse(target.exists())

    def test_wrong_existing_cache_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            target=Path(d)/"x";target.write_bytes(b"bad")
            with self.assertRaises(ValueError):download([self.url],target,expected=self.sha,size=len(self.data))
            self.assertEqual(target.read_bytes(),b"bad")

    def test_brown_fresh_download_and_resume_under_group_writable_umask(self):
        with tempfile.TemporaryDirectory() as d:
            env = Path(d)
            dest = env / "nltk_data" / "corpora" / "brown.zip"
            original = os.umask(0o002)
            try:
                with patch("download_and_extract.BROWN_SHA256", self.sha), \
                     patch("download_and_extract.request", side_effect=lambda *a, **kw: urllib.request.urlopen(self.url)), \
                     patch("download_and_extract.run_cmd") as runner:
                    prepare_brown(env, sys.executable)
                    for path in (dest.parent.parent, dest.parent, dest):
                        self.assertEqual(path.stat().st_mode & 0o777, 0o700 if path.is_dir() else 0o600)
                        path.chmod(0o775 if path.is_dir() else 0o664)
                    prepare_brown(env, sys.executable)
                    for path in (dest.parent.parent, dest.parent, dest):
                        self.assertEqual(path.stat().st_mode & 0o777, 0o700 if path.is_dir() else 0o600)
                    self.assertEqual(runner.call_count, 2)
                    self.assertEqual(self.ranges, [None])
                    self.assertEqual(dest.read_bytes(), self.data)
            finally:
                os.umask(original)


class MetadataTests(unittest.TestCase):
    def test_checksum_selection_and_status_gate(self):
        names=["enwiktionary-20261101-pages-articles-multistream1.xml-p1p5.bz2",
               "enwiktionary-20261101-pages-articles-multistream1.xml-p6p10.bz2"]
        sums=("\n".join("a"*40+"  "+name for name in names)+"\n"+"b"*40+"  unrelated.sql.gz\n"+"c"*40+"  unrelated.sql.gz").encode()
        self.assertEqual([x["name"] for x in parse_sha1s(sums,"en","20261101")],names)
        self.assertRaises(ValueError,parse_sha1s,sums.replace(b"p6p10",b"p7p10"),"en","20261101")
        status={"jobs":{"articlesmultistreamdump":{"status":"done","files":{x:{"size":15} for x in names}}}}
        def fetch(url):return json.dumps(status).encode() if url.endswith("dumpstatus.json") else sums
        with patch("download_and_extract.fetch_bytes",side_effect=fetch):
            plan,_=plan_edition("en","20261101",["https://fixture.invalid"])
            self.assertEqual(len(plan["files"]),2)
            status["jobs"]["articlesmultistreamdump"]["status"]="in-progress"
            with self.assertRaises(RuntimeError):plan_edition("en","20261101",["https://fixture.invalid"])

    def test_archived_download_receipts_and_freeze(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            with patch("download_and_extract.fetch_bytes",side_effect=OSError("offline")):
                plan=resolve_plan(root,"20261201","20261213")
                self.assertEqual(len(plan["en"]["files"]),10)
                self.assertEqual(sum(x["size"] for x in plan["en"]["files"]),2027783488)
                self.assertEqual(plan,resolve_plan(root))
                with self.assertRaises(ValueError):resolve_plan(root,"20261101",None)
            with patch("download_and_extract.fetch_bytes",return_value=b"changed or corrupt metadata"):
                with self.assertRaises(RuntimeError):plan_edition("pl","20261201")

    def test_brown_is_verified_before_import(self):
        with tempfile.TemporaryDirectory() as d:
            dest=Path(d)/"nltk_data"/"corpora"/"brown.zip"
            dest.parent.mkdir(parents=True)
            dest.write_bytes(b"damaged")
            with patch("download_and_extract.run_cmd") as runner:
                with self.assertRaises(ValueError):prepare_brown(Path(d),sys.executable)
                runner.assert_not_called()

    def test_brown_rejects_links_without_changing_their_target(self):
        with tempfile.TemporaryDirectory() as d:
            env = Path(d)
            dest = env / "nltk_data" / "corpora" / "brown.zip"
            dest.parent.mkdir(parents=True)
            other = env / "other"
            other.write_bytes(b"untouched")
            other.chmod(0o664)
            for path in (dest, dest.with_suffix(".zip.part")):
                path.symlink_to(other)
                with self.assertRaises(PermissionError):
                    prepare_brown(env, sys.executable)
                path.unlink()
            dest.hardlink_to(other)
            with self.assertRaises(PermissionError):
                prepare_brown(env, sys.executable)
            self.assertEqual(other.stat().st_mode & 0o777, 0o664)
            self.assertEqual(other.read_bytes(), b"untouched")

    def test_sgjp_crc_and_header(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"sample.gz";p.write_bytes(gzip.compress(b"#!DICT-ID pl.sgjp.fixture\n#</COPYRIGHT>\n"))
            validate_sgjp(p)
            p.write_bytes(p.read_bytes()[:-3])
            with self.assertRaises(EOFError):validate_sgjp(p)

    def test_cpu_ram_cap(self):
        with patch("download_and_extract.cpu_budget",return_value=16),patch("download_and_extract.memory_available",return_value=32*1024**3):
            self.assertEqual(choose_workers()[0],16)
        with patch("download_and_extract.cpu_budget",return_value=16),patch("download_and_extract.memory_available",return_value=8*1024**3):
            self.assertEqual(choose_workers()[0],4)
            self.assertEqual(choose_workers(7)[0],7)


class MatchTests(unittest.TestCase):
    def test_sqlite_cpu_prefilter_exact(self):
        with sqlite3.connect(":memory:") as db:
            db.executescript("CREATE TABLE wanted(lemma,surface,PRIMARY KEY(lemma,surface)); CREATE TABLE ref(lemma,surface,ord,id,tag,qualifier);")
            db.executemany("INSERT INTO wanted VALUES (?,?)",[("być","byłem"),("żółć","żółci")])
            rows=[("być","byłem",1,"być","praet",""),("byc","byłem",2,"byc","bad",""),("żółć","żółci",3,"żółć","subst",""),("żółć","zolci",4,"żółć","bad","")]
            disk=ExactMatcher(db,mode="disk",gpu="off")
            insert_batch(db,disk,rows)
            expected=db.execute("SELECT * FROM ref ORDER BY ord").fetchall()
            db.execute("DELETE FROM ref")
            with patch("download_and_extract.memory_available",return_value=32*1024**3):
                cpu=ExactMatcher(db,mode="auto",gpu="off")
                insert_batch(db,cpu,rows)
            self.assertEqual(expected,db.execute("SELECT * FROM ref ORDER BY ord").fetchall())
            self.assertEqual(len(expected),2)

    def test_disk_fallback_low_ram(self):
        with sqlite3.connect(":memory:") as db:
            db.execute("CREATE TABLE wanted(lemma,surface)")
            db.execute("INSERT INTO wanted VALUES ('a','b')")
            with patch("download_and_extract.memory_available",return_value=1024**3):
                m=ExactMatcher(db,mode="auto",gpu="off")
            self.assertIsNone(m.match([("a","b",1,"a","x","")]))


@unittest.skipUnless(importlib.util.find_spec("wiktextract"),"requires pinned extractor environment")
class FullLocalFixtureTest(unittest.TestCase):
    def test_download_full_processing_and_resume(self):
        from test_polish_direct_stage8 import xml_content
        from download_and_extract import main
        repo=Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)/"work";root.mkdir()
            date="20261101"
            plname=f"plwiktionary-{date}-pages-articles-multistream.xml.bz2"
            enname=f"enwiktionary-{date}-pages-articles-multistream1.xml-p1p5.bz2"
            sgname="sgjp-20261101.tab.gz"
            blobs={
                plname:xml_content([("dom",0,"== dom ({{język polski}}) ==\n===znaczenia===\n''rzeczownik, rodzaj męskorzeczowy''\n: (1.1) budynek"),("Szablon:język polski",10,'<span id="pl">język polski</span>')]),
                enname:xml_content([("dom",0,"==Polish==\n===Noun===\n# house\n"),("pies",0,"==Polish==\n===Noun===\n# dog\n")]),
                sgname:gzip.compress(b"#!DICT-ID pl.sgjp.fixture\n#<COPYRIGHT>\nfixture\n#</COPYRIGHT>\ndomu\tdom:1\tsubst:sg:gen:m3\n"),
            }
            class Handler(http.server.BaseHTTPRequestHandler):
                def do_GET(self):
                    blob=blobs[self.path[1:]]
                    self.send_response(200);self.send_header("Content-Length",str(len(blob)));self.end_headers();self.wfile.write(blob)
                def log_message(self,*args):pass
            server=http.server.ThreadingHTTPServer(("127.0.0.1",0),Handler)
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            base=f"http://127.0.0.1:{server.server_port}"
            plan={"schema":"linguawiki.local-source-plan.v1","date":date,
                  "sgjp":{"date":date,"name":sgname,"url":base+"/"+sgname,"known_sha256":None}}
            for ed,name in (("pl",plname),("en",enname)):
                sha=hashlib.sha1(blobs[name]).hexdigest();sums=f"{sha}  {name}\n".encode()
                fname=ed+"-sha1sums.txt";dst=root/"downloads"/ed/fname
                dst.parent.mkdir(parents=True);dst.write_bytes(sums)
                plan[ed]={"edition":ed,"date":date,"checksum_file":fname,
                          "checksum_sha256":hashlib.sha256(sums).hexdigest(),
                          "files":[{"name":name,"sha1":sha,"size":len(blobs[name]),"urls":[base+"/"+name]}]}
            write_json(root/"source-plan.json",plan)
            try:
                argv=["--work",str(root),"--repo",str(repo),"--workers","2","--min-free-gib","0"]
                # Real downloads and processing; reuse the tested venv rather
                # than hitting PyPI/GitHub in the unit test.
                with patch("download_and_extract.install_environment",return_value=(Path(sys.executable),"off",None)):
                    self.assertEqual(main(argv),0)
                    outputs=list((root/"processing"/"hybrid-generations").glob("*/checkpoint.json"))
                    self.assertEqual(len(outputs),1)
                    result=json.loads((outputs[0].parent/"hybrid.json").read_text())
                    self.assertEqual(result["records"],3)
                    self.assertEqual(result["integrity"],"ok")
                    self.assertEqual(main(argv),0)
                    self.assertEqual(list((root/"processing"/"hybrid-generations").glob("*/checkpoint.json")),outputs)
            finally:
                server.shutdown();server.server_close();thread.join()


if __name__=="__main__":unittest.main()
