"""Bounded dictionary fixture for repeating read-only Polish entry checks."""
from contextlib import closing, contextmanager
import json
import sqlite3

from build_hybrid_staging import decode, encode, folded, suggest
from polish_progress import track

VERSION = "linguawiki.frequency-fixture.v1"


def capture(db, grammar, report):
    rows = report["cases"] + report["extra_controls"]
    wanted = {"być", "dobry", "znanie"}
    suggestions = set()
    for row in rows:
        word = row["word"]
        wanted.add(word)
        wanted.update(row["targets"])
        wanted.update(row["expected_any"])
        wanted.update(e["lemma"] for e in row["alternate_form_evidence"])
        hits = suggest(db, word, 20)
        suggestions.update(hits)
        wanted.update(hit for hit in hits if folded(hit) == folded(word))

    records, evidence, links, paradigms = [], [], [], {}
    for word in track(sorted(wanted), "Amostra para repetir o teste", len(wanted), "títulos", 10):
        query = """SELECT r.id,r.edition,r.ordinal,r.lexical_senses,r.glosses,r.form_senses,r.payload
                   FROM title t JOIN record r ON r.title_id=t.id WHERE t.exact_key=? ORDER BY r.id"""
        for rid, ed, ordinal, lexical, glosses, forms, blob in db.execute(query, (word,)):
            records.append([rid, word, ed, ordinal, lexical, glosses, forms, decode(blob)])
            evidence.extend([rid, t] for t, in db.execute(
                "SELECT target FROM form_evidence WHERE record_id=? ORDER BY target", (rid,)))
            link = grammar.execute("""SELECT p.id,l.gaps,p.payload FROM link l
                                JOIN paradigm p ON p.id=l.paradigm WHERE l.record_id=?""", (rid,)).fetchone()
            if link:
                pid, gaps, payload = link
                links.append([rid, pid, json.loads(gaps)])
                if pid not in paradigms:
                    paradigms[pid] = decode(payload)
    return {"schema": VERSION, "titles": sorted(suggestions | {r[1] for r in records}),
            "records": records, "evidence": evidence, "links": links, "paradigms": list(paradigms.items()),
            "sources": ["Wiktionary contributors (pl.wiktionary.org and en.wiktionary.org)",
                        "SGJP, grammatical data only", "wordfreq 3.1.1, see tools/data/pl-top500.json"],
            "scope": "Local diagnostic subset. Other titles may be suggestion labels only. No full index."}


@contextmanager
def restore(snapshot):
    """Only load data, never execute SQL supplied in a report."""
    if snapshot["schema"] != VERSION:
        raise ValueError("Unknown replay schema")
    with closing(sqlite3.connect(":memory:")) as db, closing(sqlite3.connect(":memory:")) as grammar:
        db.executescript("""
            CREATE TABLE title(id INTEGER PRIMARY KEY,exact_key TEXT UNIQUE,search_key TEXT);
            CREATE INDEX prefix ON title(search_key,exact_key);
            CREATE TABLE record(id INTEGER PRIMARY KEY,title_id,edition,ordinal,lexical_senses,glosses,form_senses,payload);
            CREATE INDEX by_title ON record(title_id);
            CREATE TABLE form_evidence(record_id,target);
            CREATE INDEX by_record ON form_evidence(record_id);
        """)
        ids = {title: i for i, title in enumerate(snapshot["titles"])}
        db.executemany("INSERT INTO title VALUES(?,?,?)", ((i,w,folded(w)) for w,i in ids.items()))
        db.executemany("INSERT INTO record VALUES(?,?,?,?,?,?,?,?)",
                       ((rid,ids[w],ed,n,l,g,f,encode(record))
                        for rid,w,ed,n,l,g,f,record in snapshot["records"]))
        db.executemany("INSERT INTO form_evidence VALUES(?,?)", snapshot["evidence"])
        grammar.executescript("""
            CREATE TABLE link(record_id INTEGER PRIMARY KEY,paradigm,gaps);
            CREATE TABLE paradigm(id INTEGER PRIMARY KEY,payload);
        """)
        grammar.executemany("INSERT INTO paradigm VALUES(?,?)",
                            ((pid, encode(payload)) for pid,payload in snapshot["paradigms"]))
        grammar.executemany("INSERT INTO link VALUES(?,?,?)",
                            ((rid,pid,json.dumps(gaps)) for rid,pid,gaps in snapshot["links"]))
        for connection in (db, grammar):
            connection.execute("PRAGMA query_only=ON")
        yield db, grammar
