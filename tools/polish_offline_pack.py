"""Experimental bilingual Polish offline database with compressed entry bodies."""
from collections import Counter
from contextlib import closing
import json
import sqlite3
import zlib

from build_dictionary_pack import grammatical_features, etymology, translations
from build_hybrid_staging import decode, exact, folded, suggest
from polish_entry_grammar import tables_for
from polish_entry_reader import interpret
from polish_progress import track, emit

FORMAT = "linguawiki.pl-hybrid-offline.v1"
DDL = """
PRAGMA foreign_keys=ON;
PRAGMA journal_mode=DELETE;
PRAGMA synchronous=NORMAL;
PRAGMA cache_size=-65536;
PRAGMA temp_store=FILE;
CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT NOT NULL) WITHOUT ROWID;
CREATE TABLE title(id INTEGER PRIMARY KEY,exact_key TEXT NOT NULL UNIQUE,search_key TEXT NOT NULL);
CREATE TABLE entry(id INTEGER PRIMARY KEY,title_id INTEGER NOT NULL REFERENCES title,
                   edition TEXT NOT NULL CHECK(edition IN ('pl','en')),ordinal INTEGER NOT NULL,
                   pos TEXT NOT NULL, senses INTEGER NOT NULL,payload BLOB NOT NULL);
CREATE TABLE paradigm(id INTEGER PRIMARY KEY,payload BLOB NOT NULL);
CREATE TABLE link(record_id INTEGER PRIMARY KEY REFERENCES entry,paradigm INTEGER NOT NULL REFERENCES paradigm,
                  gaps TEXT NOT NULL);
"""


def compact(data):
    return {k:v for k,v in data.items() if v not in (None,"",[],{})}


def pick(data, keys):
    return compact({key:data.get(key) for key in keys.split()})


def project(record, edition, evidence):
    view = interpret(record, edition, evidence)
    senses = []
    for index, text in zip(view["definition_indices"], view["definitions"], strict=True):
        raw = record["senses"][index]
        examples = [pick(e, "text translation english roman ref") for e in raw.get("examples") or [] if e.get("text")]
        senses.append(compact(dict(source_index=index+1, definition=text, examples=examples,
                                   **pick(raw, "tags raw_tags sense_index topics"))))
    analyses = [pick(a,"target tags usage source_sense_id missing_dimensions alternative_dimensions not_applicable_dimensions")
                for a in view["analyses"]]
    forms = [pick(f,"form tags raw_tags roman") for f in record.get("forms") or []
             if f.get("form") and not {"inflection-template","table-tags","error-unrecognized-form"} & set(f.get("tags") or [])]
    terms = [pick(t,"word code lang sense sense_index tags raw_tags roman") for t in translations(record) if t.get("word")]
    return compact(dict(senses=senses, pronunciations=view["pronunciations"],
                        targets=view["targets"], analyses=analyses, examples=view["examples"],
                        features=grammatical_features(record), etymology=etymology(record),
                        translations=terms, forms=forms,
                        form_senses=[pick(s,"glosses tags raw_tags form_of examples") for s in record.get("senses") or []
                                     if s.get("form_of") or "form-of" in (s.get("tags") or [])]))


def create(source, grammar, destination, metadata):
    # The caller owns a fresh private output directory.
    with destination.open("xb"):
        pass
    counts = Counter()
    with closing(sqlite3.connect(destination)) as db:
        db.executescript(DDL)
        db.executemany("INSERT INTO meta VALUES(?,?)", {**metadata, "schema":FORMAT,
            "headword_language":"pl", "release_ready":"false", "payload_encoding":"zlib+utf8-json"}.items())
        count = source.execute("SELECT count(*) FROM title").fetchone()[0]
        titles = source.execute("SELECT id,exact_key,search_key FROM title ORDER BY id")
        db.executemany("INSERT INTO title VALUES(?,?,?)",track(titles,"Índice de busca",count,"títulos"))
        counts["titles"] = count
        db.commit()
        n = source.execute("SELECT count(*) FROM record").fetchone()[0]
        records = source.execute("""SELECT r.id,r.title_id,t.exact_key,r.edition,r.ordinal,r.payload
            FROM record r JOIN title t ON t.id=r.title_id ORDER BY r.id""")
        evidence = iter(source.execute("SELECT record_id,target FROM form_evidence ORDER BY record_id"))
        current = next(evidence,None)
        for rid,tid,title,ed,ordinal,blob in track(records,"Verbetes e flexões",n):
            raw = decode(blob)
            if raw.get("lang_code") != "pl" or exact(raw.get("word","")) != title:
                raise ValueError(f"Unexpected source row {rid}")
            targets = set()
            while current and current[0] == rid:
                targets.add(current[1])
                current = next(evidence,None)
            data = project(raw,ed,targets)
            senses = len(data.get("senses",[]))
            counts[ed+"_records"] += 1
            counts["senses"] += senses
            counts["translations"] += len(data.get("translations",[]))
            counts["without_gloss_or_route"] += int(not senses and not data.get("targets"))
            packed = zlib.compress(json.dumps(data,ensure_ascii=False,separators=(",",":")).encode(),3)
            db.execute("INSERT INTO entry VALUES(?,?,?,?,?,?,?)",
                       (rid,tid,ed,ordinal,raw.get("pos") or "unknown",senses,packed))
        if current or counts["pl_records"] + counts["en_records"] != n:
            raise ValueError("Source row count or form link mismatch")
        db.commit()
        for table, cols in [("paradigm","id,payload"),("link","record_id,paradigm,gaps")]:
            total = grammar.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            rows = grammar.execute(f"SELECT {cols} FROM {table} ORDER BY 1")
            db.executemany(f"INSERT INTO {table}({cols}) VALUES({','.join('?' for _ in cols.split(','))})",
                           track(rows,"Gramática · "+table,total))
            counts[table] = total
        db.commit()
        emit("Ordenando o índice de títulos",force=True)
        db.execute("CREATE INDEX prefix ON title(search_key,exact_key)")
        emit("Ordenando as edições dos verbetes",force=True)
        db.execute("CREATE INDEX by_title ON entry(title_id,edition,ordinal)")
        db.execute("ANALYZE")
        db.commit()
        emit("Conferindo a integridade do pacote",force=True)
        if db.execute("PRAGMA integrity_check").fetchone() != ("ok",) or db.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("Failed database integrity check")
        counts["defined_titles"] = db.execute("SELECT count(DISTINCT title_id) FROM entry WHERE senses>0").fetchone()[0]
    return dict(counts)


def candidates(db, query, limit=20):
    """Prefer exact spelling even when the prefix window is truncated."""
    if not 1 <= limit <= 100:
        raise ValueError("limit must be 1..100")
    term = exact(query.strip())
    if not term:
        return []
    result = []
    for spelling in (term,term+".") if term.isalpha() else (term,):
        if db.execute("SELECT 1 FROM title WHERE exact_key=?", (spelling,)).fetchone():
            result.append(spelling)
    variants = db.execute("SELECT exact_key FROM title WHERE search_key=? ORDER BY exact_key LIMIT ?",(folded(term),limit))
    ordered = [w for w in result if w == term] + [w for w, in variants] + result + suggest(db,term,limit)
    return list(dict.fromkeys(ordered))[:limit]


def entries(db, title, preferred="pl"):
    if preferred not in ("pl","en"):
        raise ValueError("Unknown definition language")
    rows = db.execute("""SELECT e.id,e.edition,e.pos,e.payload FROM entry e JOIN title t ON e.title_id=t.id
        WHERE t.exact_key=? ORDER BY e.edition<>?,e.ordinal""",(exact(title),preferred))
    return [dict(id=rid,edition=ed,pos=pos,**decode(blob)) for rid,ed,pos,blob in rows]


def read_entry(db, title, preferred="pl"):
    rows = entries(db,title,preferred)
    for row in rows:
        row["tables"] = tables_for(db,row["id"])
    return rows
