#!/usr/bin/env python3
"""Build a compact, source-preserving experimental hybrid SQLite index.

Accept verified bounded snapshots produced by collect_direct_shards.py.
The database is deliberately NOT a schema-2 Android pack. It stores
independent source records, compressed lossless payloads, and explicit
form evidence as a separate lookup layer. No Kaikki, AI, or network.
"""
from polish_progress import track, emit, verified_digest
import argparse
from collections import Counter
import json
from pathlib import Path
import sqlite3
import time
import unicodedata
import zlib

from build_dictionary_pack import records,real_senses,sense_definition,is_form_sense
from polish_direct_sample import digest
from polish_headword_forms import recover_record


SCHEMA="linguawiki.hybrid-staging.v1"


def exact(s):
    return unicodedata.normalize("NFC",s)


def folded(s):
    return exact(s).casefold()


def encode(row):
    return zlib.compress(json.dumps(row,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode(),6)


def decode(blob):
    return json.loads(zlib.decompress(blob))


def verify_snapshot(stream,report,edition):
    value=json.loads(report.read_text())
    if (value.get("schema")!="linguawiki.direct-bounded-snapshot.v1"
        or value.get("edition")!=edition or value.get("output_sha256")!=digest(stream)):
        raise ValueError("Snapshot hash or edition mismatch")
    if not value.get("completed_indices") or value.get("statuses",{}).get("ok",0)!=sum(value["statuses"].values()):
        raise ValueError("Incomplete/failed snapshot pages")
    return value


def attach_reference(db,path,report_path,en_digest):
    """Attach independent SGJP audit evidence, never replace source tags."""
    report=json.loads(report_path.read_text())
    if (report.get("schema")!="linguawiki.polish-form-reference-audit.v1"
        or report.get("audit_sha256")!=digest(path)
        or report.get("lexical_source_sha256")!=en_digest):
        raise ValueError("Reference audit does not belong to this English snapshot")
    db.execute("INSERT INTO meta VALUES (?,?)",("sgjp_reference_report",json.dumps(report,sort_keys=True)))
    previous=-1;ordinal=0;counts=Counter()
    with path.open(encoding="utf8") as f:
        for line in track(f,"SQLite · evidências",report["analyses"],"análises"):
            row=json.loads(line);record_order=row["record_order"]
            if record_order<previous:raise ValueError("Reference record order reversed")
            if record_order!=previous:ordinal=0;previous=record_order
            source=db.execute("""SELECT r.id,f.payload FROM record r JOIN form_evidence f ON f.record_id=r.id
                WHERE r.edition='en' AND r.ordinal=? AND f.ordinal=?""",(record_order,ordinal)).fetchone()
            if not source or decode(source[1])!=row["analysis"]:
                raise ValueError("SGJP audit source analysis mismatch")
            status=row["status"]
            db.execute("INSERT INTO reference_evidence VALUES (?,?,?,?)",
                       (source[0],ordinal,status,encode(row)))
            ordinal+=1;counts[status]+=1
    total=db.execute("SELECT count(*) FROM form_evidence").fetchone()[0]
    if sum(counts.values())!=total or dict(counts)!=report["counts"] or total!=report["analyses"]:
        raise ValueError("SGJP reference audit incomplete or divergent")
    return dict(counts)


def build(output,streams,reference=None):
    if output.exists():raise FileExistsError(output)
    # Verify all inputs before publishing a database, and write through an
    # exclusive temp path. On failure preserve no valid-looking final pack.
    checked=[(ed,path,verify_snapshot(path,report,ed)) for ed,path,report in streams]
    if sorted(ed for ed,_,_ in checked)!=["en","pl"]:raise ValueError("Exactly PL and EN required")
    temp=output.with_name(output.name+".partial")
    if temp.exists():raise FileExistsError(temp)
    db=sqlite3.connect(temp)
    started=time.monotonic()
    counts=Counter()
    try:
        db.executescript("""
        PRAGMA foreign_keys=ON;
        PRAGMA journal_mode=DELETE;
        PRAGMA synchronous=NORMAL;
        CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
        CREATE TABLE source(edition TEXT PRIMARY KEY, provenance TEXT NOT NULL);
        CREATE TABLE title(id INTEGER PRIMARY KEY, exact_key TEXT UNIQUE NOT NULL, search_key TEXT NOT NULL);
        CREATE TABLE record(id INTEGER PRIMARY KEY, title_id INTEGER NOT NULL REFERENCES title(id),
          edition TEXT NOT NULL REFERENCES source(edition),ordinal INTEGER NOT NULL,pos TEXT NOT NULL,
          lexical_senses INTEGER NOT NULL,glosses INTEGER NOT NULL,form_senses INTEGER NOT NULL,
          payload BLOB NOT NULL,UNIQUE(edition,ordinal));
        CREATE TABLE form_evidence(record_id INTEGER NOT NULL REFERENCES record(id),
          ordinal INTEGER NOT NULL,target TEXT NOT NULL, classification TEXT NOT NULL, payload BLOB NOT NULL,
          PRIMARY KEY(record_id,ordinal)) WITHOUT ROWID;
        CREATE TABLE reference_evidence(record_id INTEGER NOT NULL,ordinal INTEGER NOT NULL,status TEXT NOT NULL,
          payload BLOB NOT NULL,PRIMARY KEY(record_id,ordinal),
          FOREIGN KEY(record_id,ordinal) REFERENCES form_evidence(record_id,ordinal)) WITHOUT ROWID;
        """)
        db.executemany("INSERT INTO meta VALUES (?,?)",[("schema",SCHEMA),("release_ready","false"),("headword_language","pl"),("payload_encoding","zlib+utf8-json")])
        for ed,path,provenance in checked:
            db.execute("INSERT INTO source VALUES (?,?)",(ed,json.dumps(provenance,sort_keys=True)))
            read=0
            for ordinal,row in enumerate(track(records(path,"pl"),"SQLite · registros "+ed.upper(),provenance["records"])):
                word=row.get("word")
                if not isinstance(word,str) or not word:raise ValueError("Missing source title")
                word=exact(word)
                db.execute("INSERT OR IGNORE INTO title(exact_key,search_key) VALUES (?,?)",(word,folded(word)))
                tid=db.execute("SELECT id FROM title WHERE exact_key=?",(word,)).fetchone()[0]
                senses=row.get("senses") or []
                cursor=db.execute("""INSERT INTO record(title_id,edition,ordinal,pos,lexical_senses,glosses,form_senses,payload)
                    VALUES (?,?,?,?,?,?,?,?)""",(tid,ed,ordinal,row.get("pos") or "unknown",len(real_senses(row)),
                    sum(bool(sense_definition(s)) for s in senses),sum(is_form_sense(s) for s in senses),encode(row)))
                if ed=="en":
                    status,analyses=recover_record(row,evidence_mode=True)
                    counts[status]+=1
                    db.executemany("INSERT INTO form_evidence VALUES (?,?,?,?,?)",
                        [(cursor.lastrowid,i,a["target"],a["source_classification"],encode(a)) for i,a in enumerate(analyses)])
                read+=1
                if read%5000==0:db.commit()
            if read!=provenance["records"]:raise ValueError("Record count does not match snapshot")
            db.commit()
        reference_counts=attach_reference(db,*reference,next(meta["output_sha256"] for ed,_,meta in checked if ed=="en")) if reference else {}
        indexes = ("CREATE INDEX title_search ON title(search_key,exact_key)",
                   "CREATE INDEX record_title ON record(title_id,edition,ordinal)",
                   "CREATE INDEX evidence_target ON form_evidence(target)")
        for sql in track(indexes,"SQLite · indexação",len(indexes),"índices",1):
            db.execute(sql)
        db.commit()
        emit("SQLite · verificação de integridade\nAguardando a verificação interna do banco")
        integrity=db.execute("PRAGMA integrity_check").fetchone()[0]
        errors=db.execute("PRAGMA foreign_key_check").fetchall()
        if integrity!="ok" or errors:raise ValueError("Staging integrity failed")
        report={"schema":SCHEMA,"release_ready":False,"integrity":integrity,"foreign_key_violations":len(errors),
                "titles":db.execute("SELECT count(*) FROM title").fetchone()[0],
                "records":db.execute("SELECT count(*) FROM record").fetchone()[0],
                "record_counts_by_edition":dict(db.execute("SELECT edition,count(*) FROM record GROUP BY edition")),
                "form_evidence_by_classification":dict(db.execute("SELECT classification,count(*) FROM form_evidence GROUP BY classification")),
                "recovery_statuses":dict(counts),"reference_statuses":reference_counts,"source_scope":{ed:meta for ed,_,meta in checked}}
        coverage=Counter()
        titles=db.execute("""SELECT t.id,group_concat(DISTINCT CASE WHEN glosses>0 THEN edition END),
                 group_concat(DISTINCT CASE WHEN lexical_senses>0 THEN edition END)
                 FROM title t JOIN record r ON r.title_id=t.id GROUP BY t.id""")
        for _, langs,real in track(titles,"SQLite · cobertura",report["titles"],"títulos"):
            key=lambda a: "+".join(sorted(a.split(","))) if a else "none"
            coverage["gloss:"+key(langs)]+=1;coverage["lexical:"+key(real)]+=1
        report["coverage"]=dict(coverage)
        db.close();db=None
        temp.replace(output)
        report["bytes"]=output.stat().st_size
        report["sha256"]=verified_digest(output,"SQLite · verificação do arquivo")
        report["elapsed_seconds"]=round(time.monotonic()-started,3)
        return report
    finally:
        if db is not None:db.close()


def options(db,title,preferred="pl"):
    rows=db.execute("""SELECT r.edition,max(r.glosses>0),max(r.lexical_senses>0),
      max(r.form_senses>0 OR EXISTS(SELECT 1 FROM form_evidence f WHERE f.record_id=r.id))
      FROM record r JOIN title t ON t.id=r.title_id WHERE t.exact_key=? GROUP BY r.edition ORDER BY r.edition""",(exact(title),)).fetchall()
    # A valid form-only entry is not a lexical definition. Distinguish the
    # available source views and choose a lexical view first if possible.
    variants=[ed for ed,g,l,f in rows if g or f]
    lexical=[ed for ed,g,l,f in rows if l]
    glosses=[ed for ed,g,l,f in rows if g]
    forms=[ed for ed,g,l,f in rows if f]
    available=lexical or glosses or forms
    selected=preferred if preferred in available else "pl" if "pl" in available else available[0] if available else None
    return {"source_editions":[r[0] for r in rows],"renderable_editions":variants,
            "lexical_definition_editions":lexical,"gloss_editions":glosses,"form_editions":forms,"selected":selected}


def prefix_upper(s):
    for i in range(len(s)-1,-1,-1):
        if ord(s[i])<0x10ffff:
            v=ord(s[i])+1
            if 0xd800<=v<=0xdfff:v=0xe000
            return s[:i]+chr(v)
    return None


def suggest(db,query,limit=20):
    if not 1<=limit<=100:raise ValueError("limit must be 1..100")
    key=folded(query.strip())
    if not key:return []
    upper=prefix_upper(key)
    sql="SELECT exact_key FROM title WHERE search_key>=?"
    params=[key]
    if upper is not None:sql+=" AND search_key<?";params.append(upper)
    sql+=" ORDER BY search_key,exact_key LIMIT ?";params.append(limit)
    return [r[0] for r in db.execute(sql,params)]


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("pl_stream","pl_report","en_stream","en_report","output","report"):
        p.add_argument(name,type=Path)
    p.add_argument("--reference-audit",type=Path);p.add_argument("--reference-report",type=Path)
    a=p.parse_args()
    if bool(a.reference_audit)!=bool(a.reference_report):p.error("Specify both reference files or neither")
    if a.report.exists():raise FileExistsError(a.report)
    report=build(a.output,[("pl",a.pl_stream,a.pl_report),("en",a.en_stream,a.en_report)],(a.reference_audit,a.reference_report) if a.reference_audit else None)
    a.report.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
    print(json.dumps(report,ensure_ascii=False,indent=2))
