"""Stage 20.1: reversible entry blocks and a reader for experimental packs."""
import ctypes as ct
import ctypes.util
from contextlib import closing
from functools import lru_cache
from itertools import zip_longest
import json
import re
import sqlite3
import zlib

from build_hybrid_staging import exact
from polish_offline_pack import DDL, FORMAT
from polish_progress import emit, track
from polish_sgjp_coverage import readonly

BLOCK_FORMAT = "linguawiki.pl-blocks.v1"
# Compact UTF-8 JSON cannot contain unescaped C0 controls. Keep token order stable.
TOKENS = tuple(('"' + w + '"').encode() for w in (
    "singular plural masculine feminine neuter virile nonvirile nominative "
    "genitive dative accusative instrumental locative vocative first-person "
    "second-person third-person past present future conditional imperative "
    "imperfective perfective tags target targets form forms analyses pronunciations"
).split())
ENCODE = {word:bytes([i+1]) for i,word in enumerate(TOKENS)}
LABEL = re.compile(b"|".join(map(re.escape,TOKENS)))
CONTROL = re.compile(rb"[\x00-\x1f]")


def tokenize(raw):
    if CONTROL.search(raw):
        raise ValueError("Token mode requires compact JSON without literal control bytes")
    return LABEL.sub(lambda match: ENCODE[match[0]],raw)


def expand(raw):
    if b"\x00" in raw:
        raise ValueError("Invalid token")
    return CONTROL.sub(lambda match: TOKENS[match[0][0]-1],raw)


class Zstd:
    """Optional system libzstd. One independent frame per block."""
    def __init__(self):
        name = ctypes.util.find_library("zstd")
        if not name:
            raise OSError("libzstd unavailable")
        self.lib = ct.CDLL(name)
        size,ptr = ct.c_size_t,ct.c_void_p
        for fn,args in (("ZSTD_compressBound",[size]),("ZSTD_compress",[ptr,size,ptr,size,ct.c_int]),
                        ("ZSTD_decompress",[ptr,size,ptr,size]),("ZSTD_isError",[size]),
                        ("ZSTD_versionNumber",[])):
            f = getattr(self.lib,fn)
            f.restype = ct.c_uint if fn in ("ZSTD_isError","ZSTD_versionNumber") else size
            f.argtypes = args
        self.version = self.lib.ZSTD_versionNumber()

    def compress(self, raw):
        capacity = self.lib.ZSTD_compressBound(len(raw))
        buf = ct.create_string_buffer(capacity)
        n = self.lib.ZSTD_compress(buf,capacity,raw,len(raw),6)
        if self.lib.ZSTD_isError(n):
            raise ValueError("Zstandard compression failed")
        return buf.raw[:n]

    def decompress(self, blob, size):
        buf = ct.create_string_buffer(size)
        n = self.lib.ZSTD_decompress(buf,size,blob,len(blob))
        if self.lib.ZSTD_isError(n) or n != size:
            raise ValueError("Zstandard block mismatch")
        return buf.raw


def metadata(db):
    return dict(db.execute("SELECT key,value FROM meta"))


def build(src, path, kib, zstd=None, binary=False):
    if metadata(src).get("schema") != FORMAT or kib not in (8,16,32,64,128):
        raise ValueError("Unsupported source or block size")
    with path.open("xb"):
        pass
    # Keep titles, source identity and grammar verbatim. Only repack the entry body.
    with closing(sqlite3.connect(path)) as out:
        out.executescript(DDL)
        out.executescript("""
            DROP TABLE entry;
            CREATE TABLE block(id INTEGER PRIMARY KEY,raw_size INTEGER NOT NULL,payload BLOB NOT NULL);
            CREATE TABLE entry(id INTEGER PRIMARY KEY,title_id INTEGER NOT NULL REFERENCES title,
                edition TEXT NOT NULL,ordinal INTEGER NOT NULL,pos TEXT NOT NULL,senses INTEGER NOT NULL,
                block_id INTEGER NOT NULL REFERENCES block,
                start INTEGER NOT NULL,length INTEGER NOT NULL);
        """)
        config = dict(schema=BLOCK_FORMAT, payload_encoding="zstd" if zstd else "zlib",
                      block_kib=str(kib), token_version="1" if binary else "0")
        out.executemany("INSERT INTO meta VALUES(?,?)",{**metadata(src),**config}.items())
        for table,columns in (("title",3),("paradigm",2)):
            out.executemany(f"INSERT INTO {table} VALUES({','.join('?'*columns)})",
                            src.execute(f"SELECT * FROM {table} ORDER BY 1"))
        out.commit()
        buf = bytearray()
        pending = []
        block_id = 1

        def flush():
            raw = bytes(buf)
            packed = zstd.compress(raw) if zstd else zlib.compress(raw,6)
            out.execute("INSERT INTO block VALUES(?,?,?)",(block_id,len(raw),packed))
            out.executemany("INSERT INTO entry VALUES(?,?,?,?,?,?,?,?,?)",pending)
            pending.clear()
            buf.clear()

        total = src.execute("SELECT count(*) FROM entry").fetchone()[0]
        for row in track(src.execute("SELECT * FROM entry ORDER BY id"),"Compactação",total):
            raw = zlib.decompress(row[-1])
            if binary:
                raw = tokenize(raw)
            if buf and len(buf)+len(raw)>kib*1024:
                flush()
                block_id += 1
            pending.append((*row[:-1],block_id,len(buf),len(raw)))
            buf.extend(raw)
        if buf:
            flush()
        out.executemany("INSERT INTO link VALUES(?,?,?)",src.execute("SELECT * FROM link ORDER BY record_id"))
        out.commit()
        emit("Organizando índices de busca",force=True)
        out.executescript("""
            CREATE INDEX prefix ON title(search_key,exact_key);
            CREATE INDEX by_title ON entry(title_id,edition,ordinal);
            ANALYZE;
        """)


class Reader:
    def __init__(self, db, zstd=None):
        self.db = db
        meta = metadata(db)
        self.blocks = meta["schema"] == BLOCK_FORMAT
        if not self.blocks and meta["schema"] != FORMAT:
            raise ValueError("Unrecognized schema")
        self.binary = meta.get("token_version") == "1"
        self.zstd = None
        if self.blocks:
            if meta["token_version"] not in ("0","1") or meta["payload_encoding"] not in ("zstd","zlib"):
                raise ValueError("Unsupported coding")
            if meta["payload_encoding"] == "zstd":
                self.zstd = zstd or Zstd()
        self.block = lru_cache(maxsize=8)(self._block)

    def _block(self, index):
        size,blob = self.db.execute("SELECT raw_size,payload FROM block WHERE id=?",(index,)).fetchone()
        if not 0 < size <= 128*1024*1024:
            raise ValueError("Invalid block length")
        raw = self.zstd.decompress(blob,size) if self.zstd else zlib.decompress(blob)
        if len(raw) != size:
            raise ValueError("Block length mismatch")
        return raw

    def raw(self, row):
        if not self.blocks:
            return zlib.decompress(row[-1])
        index,start,size = row[-3:]
        data = self.block(index)
        if start < 0 or size <= 0 or start+size > len(data):
            raise ValueError("Bad entry offset")
        raw = data[start:start+size]
        return expand(raw) if self.binary else raw

    def lookup(self, title, preferred="pl"):
        rows = self.db.execute("""SELECT e.* FROM title t JOIN entry e ON e.title_id=t.id
                        WHERE t.exact_key=? ORDER BY e.edition<>?,e.ordinal""",(exact(title),preferred))
        return [dict(id=r[0],edition=r[2],pos=r[4],**json.loads(self.raw(r))) for r in rows]

    def by_id(self, rid):
        row = self.db.execute("SELECT * FROM entry WHERE id=?",(rid,)).fetchone()
        return self.raw(row)


def verify(src, path, zstd=None):
    with closing(readonly(path)) as db:
        emit("Conferindo integridade e referências",force=True)
        if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)] or db.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("SQLite integrity failure")
        reader = Reader(db,zstd)
        if not reader.blocks:
            raise ValueError("Expected block layout")
        info = metadata(db)
        for key,value in metadata(src).items():
            if key not in ("schema","payload_encoding") and info.get(key) != value:
                raise ValueError("Lost provenance")
        for table in ("title","paradigm","link"):
            query = f"SELECT * FROM {table} ORDER BY 1"
            if any(a != b for a,b in zip_longest(src.execute(query),db.execute(query))):
                raise ValueError("Changed table "+table)
        query = "SELECT * FROM entry ORDER BY id"
        total = src.execute("SELECT count(*) FROM entry").fetchone()[0]
        pairs = zip_longest(src.execute(query),db.execute(query))
        for a,b in track(pairs,"Verificação integral",total):
            if a is None or b is None or a[:6]!=b[:6] or zlib.decompress(a[-1])!=reader.raw(b):
                raise ValueError("Entry mismatch at "+str((a or b)[0]))
        return total
