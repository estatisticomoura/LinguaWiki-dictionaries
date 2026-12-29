#!/usr/bin/env python3
"""Turn the result of run_polish_complete.py into a base pack ready for distribution.

Copies only what readers need, adds attribution and licence notices, groups the entries
in compressed blocks and checks every record against the original database.
"""
import argparse
import contextlib
import gzip
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import urllib.request
import zlib

SCHEMA = "linguawiki.pl-hybrid-offline.v1"
MB = 1024**2


def check(ok, message):
    if not ok:
        raise ValueError(message)


def digest(stream):
    return hashlib.file_digest(stream, "sha256").hexdigest()


def inspect(report):
    info = json.loads(report.read_text())
    tests = info["tests"]
    check(tests["validation_passed"] is True and not tests["source_mismatches"]
          and not tests["stratified"]["mismatches"] and not tests["new_primary_failures"]
          and tests["first_exact"] >= 494 and tests["source_panels"]["all"]["lemma_reached"] == 96
          and all(tests["grammar_controls"].values()), "Falha na validação da etapa 20.")
    path = report.with_name("pl-hybrid.sqlite")
    check(path.stat().st_size == info["bytes"], "Tamanho divergente.")
    with path.open("rb") as stream:
        check(digest(stream) == info["sha256"], "SHA-256 divergente.")
    return path, info


def prepare(path, info, target):
    with contextlib.closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True)) as db:
        meta = dict(db.execute("SELECT key,value FROM meta"))
        check(meta["schema"] == SCHEMA and meta["headword_language"] == "pl" and
              meta["payload_encoding"] == "zlib+utf8-json" and
              json.loads(meta["identity"]) == info["identity"], "Formato ou origem incompatível.")
        check(db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
              and db.execute("PRAGMA foreign_key_check").fetchone() is None, "SQLite inconsistente.")
        counts = info["counts"]
        check(counts["defined_titles"] >= 100000 and db.execute(
            "SELECT count(distinct title_id) FROM entry WHERE senses>0").fetchone()[0] ==
            counts["defined_titles"], "Base incompleta ou demonstrativa.")
        for edition in ("pl", "en"):
            check(db.execute("SELECT count(*) FROM entry WHERE edition=?", (edition,)).fetchone()[0]
                  == counts[edition+"_records"] and meta.get("wiktionary_"+edition), "Edição incompleta.")
        notice = meta.get("grammar_license_notice", "")
        if not all(word in notice.upper() for word in ("SALONI","WARRANTIES","REDISTRIBUTION","SUCH DAMAGE")):
            from html.parser import HTMLParser
            class LicenseText(HTMLParser):
                def handle_data(self, data):
                    parts.append(data)
            parts = []
            with urllib.request.urlopen("https://morfeusz.sgjp.pl/doc/license/en", timeout=40) as response:
                LicenseText().feed(response.read().decode())
            notice = " ".join(" ".join(parts).split())
            start = notice.index("The copyright holder")
            end = notice.index("SUCH DAMAGE", start) + len("SUCH DAMAGE")
            notice = notice[start:end] + "."
        check("Saloni" in notice and "WARRANTIES" in notice.upper() and "REDISTRIBUTION" in notice.upper(),
              "Aviso SGJP incompleto.")
        attribution = ("PL + EN — LinguaWiki. Adapted, extracted and reorganized from Wiktionary contributors "
                       "(Polish entries, both editions), CC BY-SA 4.0 https://creativecommons.org/licenses/by-sa/4.0/ . "
                       "For authors and history use https://pl.wiktionary.org/wiki/ and https://en.wiktionary.org/wiki/ "
                       "followed by the entry title (spaces as underscores), then History. "
                       "SGJP inflectional data: BSD-2-Clause https://morfeusz.sgjp.pl/doc/license/en")
        # Build a separate database. Never ship local paths, audit logs or unused SQLite pages.
        with contextlib.closing(sqlite3.connect(target)) as out:
            for table in ("meta","title","entry","paradigm","link"):
                sql = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()[0]
                out.execute(sql)
            out.executemany("INSERT INTO meta VALUES(?,?)", {
                "schema":SCHEMA, "headword_language":"pl", "payload_encoding":"zlib+utf8-json",
                "attribution":attribution, "grammar_license_notice":notice,
                "source_sha256":info["sha256"], "generation":info["identity"]["generation"],
                "channel":"prototype"}.items())
            for table in ("title","paradigm","link"):
                print("Copiando",table,flush=True)
                rows = db.execute("SELECT * FROM "+table)
                out.executemany("INSERT INTO "+table+" VALUES("+",".join("?"*len(rows.description))+")",rows)
            forms = senses = translations = 0
            defined = set()
            total = counts["pl_records"] + counts["en_records"]
            for i,row in enumerate(db.execute("SELECT id,title_id,edition,ordinal,pos,senses,payload FROM entry"),1):
                blob = row[-1]
                check(len(blob)<1800000, f"Registro {row[0]} excede o limite do leitor.")
                data = zlib.decompress(blob)
                check(len(data)<=8*MB, f"Registro {row[0]} excede 8 MiB.")
                item = json.loads(data)
                check(row[5]==len(item.get("senses",[])), "Definições inconsistentes.")
                if row[5]:
                    defined.add(row[2])
                forms += len(item.get("forms",[]))
                senses += row[5]
                translations += len(item.get("translations",[]))
                out.execute("INSERT INTO entry VALUES(?,?,?,?,?,?,?)",row)
                if i % 25000 == 0:
                    print(f"Validando {i:,}/{total:,} · {i/total:.1%}",flush=True)
            check(defined=={"pl","en"} and senses==counts["senses"] and translations==counts["translations"],
                  "Divergência nas definições ou traduções.")
            out.execute("CREATE INDEX prefix ON title(search_key,exact_key)")
            out.execute("CREATE INDEX by_title ON entry(title_id,edition,ordinal)")
            out.commit()
            check(out.execute("PRAGMA integrity_check").fetchone()==("ok",)
                  and out.execute("PRAGMA foreign_key_check").fetchone() is None,"Falha no pacote final.")
            for table in ("title","entry","paradigm","link"):
                check(out.execute("SELECT count(*) FROM "+table).fetchone() ==
                      db.execute("SELECT count(*) FROM "+table).fetchone(), "Tabela incompleta: "+table)
    return forms, attribution+"\n\n"+notice


def compact_verified(source, destination, kib=128):
    """Stage 20.1: zlib blocks for Android. Compare decoded bytes and all auxiliary rows."""
    import polish_storage
    with contextlib.closing(polish_storage.readonly(source)) as db:
        polish_storage.build(db, destination, kib, zstd=None, binary=False)
        verified = polish_storage.verify(db, destination)
        check(verified == db.execute("SELECT count(*) FROM entry").fetchone()[0],
              "Verificação incompleta.")
    with contextlib.closing(polish_storage.readonly(destination)) as db:
        check(db.execute("SELECT count(*) FROM block WHERE raw_size>8388608 OR length(payload)>=1800000").fetchone()[0] == 0,
              "Bloco grande demais para o leitor Android.")
    print(f"{verified:,} registros conferidos · {source.stat().st_size/MB:.1f} → {destination.stat().st_size/MB:.1f} MiB", flush=True)
    return verified


def compress(path, dest):
    with path.open("rb") as src, dest.open("wb") as raw:
        with gzip.GzipFile(filename="",fileobj=raw,mode="wb",compresslevel=6,mtime=0) as gz:
            shutil.copyfileobj(src,gz,MB)
    with gzip.open(dest,"rb") as gz, path.open("rb") as src:
        check(digest(gz)==digest(src), "Compactação inválida.")
    with dest.open("rb") as f:
        return digest(f)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--work", type=Path, default=Path.home()/"LinguaWiki-local")
    parser.add_argument("--block-kib", type=int, choices=(64, 128), default=64)
    args = parser.parse_args()
    work = args.work.expanduser().resolve()
    reports = sorted((work/"offline-packs").glob("*/report.json"), key=lambda p: p.stat().st_mtime_ns)
    check(reports, "No offline pack found. Run tools/run_polish_complete.py first.")
    path, info = inspect(reports[-1])
    output = work/"distribution"
    output.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output) as tmp:
        prepared, blocks, packed = (Path(tmp)/name for name in ("prepared.sqlite", "pack.sqlite", "pack.gz"))
        prepare(path, info, prepared)
        compact_verified(prepared, blocks, args.block_kib)
        name = "pl-hybrid-" + compress(blocks, packed)[:16]
        blocks.replace(output/f"{name}.sqlite")
        packed.replace(output/f"{name}.sqlite.gz")
    print(output/f"{name}.sqlite")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError, sqlite3.Error) as error:
        sys.exit(f"Error: {error}")
