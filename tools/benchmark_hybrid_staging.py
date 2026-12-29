#!/usr/bin/env python3
"""Reproducible correctness/latency check for the experimental hybrid staging DB."""
from polish_progress import track, emit, verified_digest
import argparse
import json
from pathlib import Path
import random
import sqlite3
import statistics
import time

from build_dictionary_pack import records
from build_hybrid_staging import decode, suggest, options, prefix_upper, SCHEMA
from polish_direct_sample import digest


def benchmark(database,pl,en,n=1000):
    if not 10<=n<=100000:raise ValueError("Queries must be 10..100000")
    with sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro",uri=True) as db:
        if db.execute("SELECT value FROM meta WHERE key='schema'").fetchone()!=(SCHEMA,):
            raise ValueError("Not a staging DB")
        checks={}
        for ed,src in (("pl",pl),("en",en)):
            meta=json.loads(db.execute("SELECT provenance FROM source WHERE edition=?",(ed,)).fetchone()[0])
            if digest(src)!=meta["output_sha256"]:raise ValueError("Source mismatch")
            count=0
            for row,(blob,) in zip(track(records(src,"pl"),"Validação "+ed.upper(),meta["records"]),db.execute("SELECT payload FROM record WHERE edition=? ORDER BY ordinal",(ed,)),strict=True):
                if decode(blob)!=row:raise ValueError("Roundtrip mismatch")
                count+=1
            checks[ed]=count
        rng=random.Random(20261221)
        # Reservoir sample of title IDs keeps memory bounded for full corpora.
        sample=[]
        title_count=db.execute("SELECT count(*) FROM title").fetchone()[0]
        titles=db.execute("SELECT exact_key FROM title ORDER BY id")
        for i,(word,) in enumerate(track(titles,"Amostragem",title_count,"títulos"),1):
            if i<=n:sample.append(word)
            else:
                replace=rng.randrange(i)
                if replace<n:sample[replace]=word
        if not sample:raise ValueError("Empty title index")
        queries=[rng.choice(sample) for _ in range(n)]
        prefixes=[w[:rng.randint(1,min(5,len(w)))] for w in queries]
        timings={"prefix":[],"variants":[],"entry_payload":[]}
        for word,prefix in track(zip(queries,prefixes),"Desempenho da busca",n,"consultas",10):
            t=time.perf_counter_ns();suggest(db,prefix,20);timings["prefix"].append((time.perf_counter_ns()-t)/1e6)
            t=time.perf_counter_ns();options(db,word);timings["variants"].append((time.perf_counter_ns()-t)/1e6)
            t=time.perf_counter_ns()
            [decode(x[0]) for x in db.execute("SELECT r.payload FROM title t JOIN record r ON r.title_id=t.id WHERE t.exact_key=?",(word,))]
            timings["entry_payload"].append((time.perf_counter_ns()-t)/1e6)
        emit("Validação de títulos compartilhados")
        shared={}
        for (word,) in db.execute("SELECT t.exact_key FROM title t JOIN record r ON r.title_id=t.id WHERE r.lexical_senses>0 GROUP BY t.id HAVING count(DISTINCT r.edition)=2 ORDER BY t.exact_key"):
            if word and word[0].isalpha():shared[word]=options(db,word,"en")
            if len(shared)==10:break
        return {"roundtrip_records":checks,"queries_each":n,"scope":"warm local SQLite/Python; not Android runtime",
                "milliseconds":{k:{"median":round(statistics.median(v),4),"p95":round(sorted(v)[(95*n+99)//100-1],4),"max":round(max(v),4)} for k,v in timings.items()},
                "prefix_query_plan":db.execute("EXPLAIN QUERY PLAN SELECT exact_key FROM title WHERE search_key>=? AND search_key<? ORDER BY search_key,exact_key LIMIT ?",("by",prefix_upper("by"),20)).fetchall(),
                "shared_examples":shared,"database_sha256":verified_digest(database,"Validação do SQLite")}


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for x in ("database","pl_stream","en_stream","report"):p.add_argument(x,type=Path)
    p.add_argument("--queries",type=int,default=1000)
    a=p.parse_args()
    if a.report.exists():raise FileExistsError(a.report)
    r=benchmark(a.database,a.pl_stream,a.en_stream,a.queries)
    a.report.write_text(json.dumps(r,ensure_ascii=False,indent=2)+"\n")
    print(json.dumps(r,ensure_ascii=False,indent=2))
