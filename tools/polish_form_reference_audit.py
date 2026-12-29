#!/usr/bin/env python3
"""Compare explicit English Wiktionary form analyses to local SGJP.

An exact spelling/lemma/grammar match is corroboration, NOT proof of
semantic lexeme identity. Keep SGJP IDs and raw tags; never mutate
Wiktionary records or select a competing lemma automatically.
"""
from polish_progress import track, compressed_lines, emit
from contextlib import closing
import argparse
from collections import Counter, defaultdict
import gzip
import json
import sqlite3
from pathlib import Path

from polish_headword_forms import exact, DIMENSIONS
from build_dictionary_pack import records
from polish_direct_sample import digest
from polish_stage5 import header, CASE, NUM, GENDER_MAP, finite_analyses

DEGREE = {"pos":"positive","com":"comparative","sup":"superlative"}
SUPPORTED = {"noun form":{"subst","depr"}, "proper noun form":{"subst","depr"},
             "adjective form":{"adj"}, "verb form":{"fin","bedzie","impt","praet","cond","imps"},
             "participle form":{"pact","ppas"}}
DIM = (set(CASE.values()), set(NUM.values()),
       {"masculine","feminine","neuter","virile","nonvirile"},
       {"animate","inanimate"}, {"personal","nonpersonal"},
       set(DEGREE.values()), {"first-person","second-person","third-person"},
       {"present","past","future","pluperfect"},
       {"indicative","imperative","conditional","subjunctive"},
       {"participle"}, {"active","passive"}, {"deprecative"}, {"impersonal"})
GRAMMAR = set().union(*DIM)


def shapes(tag):
    f=tag.split(":"); k=f[0]
    if k=="imps":
        if len(f)==2 and set(f[1].split("."))<= {"perf","imperf"}:
            return [{"impersonal","past"}]
        return []
    if k in {"fin","bedzie","impt","praet","cond"}:
        return finite_analyses(tag)
    if k not in {"subst","depr","adj","pact","ppas","ger"} or len(f)<4:
        return []
    n,c,g=f[1:4]
    if any(x not in NUM for x in n.split(".")) or any(x not in CASE for x in c.split(".")) or any(x not in GENDER_MAP for x in g.split(".")):
        return []
    feature=set()
    if k=="adj":
        if len(f)!=5 or f[4] not in DEGREE: return []
        feature={DEGREE[f[4]]}
    elif k in {"pact","ppas"}:
        if len(f)!=6 or f[4] not in {"perf","imperf"} or f[5] not in {"aff","neg"}: return []
        feature={"participle","active" if k=="pact" else "passive"}
    elif k=="ger":
        if len(f)!=6 or g!="n" or f[4] not in {"perf","imperf"} or f[5] not in {"aff","neg"}: return []
    elif k=="depr":
        if len(f)!=4 or n!="pl" or g!="m2": return []
        feature={"deprecative"}
    elif len(f)>5 or (len(f)==5 and f[4] not in {"col","ncol","pt"}):
        return []
    result=[]
    for number in n.split("."):
        for case in c.split("."):
            for gender in g.split("."):
                mapped=GENDER_MAP[gender] if number=="sg" else ("virile" if gender=="m1" else "nonvirile")
                shape={NUM[number],CASE[case],mapped}|feature
                # Do not collapse human/nonhuman distinctions to singular
                # animate labels unless the SGJP tag is unambiguous.
                if number=="sg" and gender in {"m1","m2","m3"}:
                    shape.add("inanimate" if gender=="m3" else "animate")
                if shape not in result:result.append(shape)
    return result


def eligibility(a):
    if a.get("source_pos")=="suffix" or a["surface"].startswith("-") or a["target"].startswith("-"):
        return "bound_form_out_of_scope"
    if a["form_kind"] not in SUPPORTED:
        return "unsupported_form_kind"
    return None


def constraint_matches(a, refs):
    """Corroborate source constraints with actual atomic SGJP rows.
    Never enumerate cross-products or silently fill source tags.
    """
    reason=eligibility(a)
    if reason:return {"status":reason,"reference_ids":[]}
    if not refs:return {"status":"constraint_no_exact_pair","reference_ids":[]}
    explicit=set(a["tags"])&GRAMMAR
    missing=a.get("missing_dimensions") or []
    alternatives=a.get("alternative_dimensions") or {}
    for dim,values in alternatives.items():
        if dim not in DIMENSIONS or not values or not set(values)<=DIMENSIONS[dim] or explicit&DIMENSIONS[dim]:
            raise ValueError("Invalid alternative dimension")
    for dim in missing:
        if dim not in DIMENSIONS or explicit&DIMENSIONS[dim] or dim in alternatives:
            raise ValueError("Invalid missing dimension")
    candidates={}
    for identifier,tag,qualifier in refs:
        if tag.split(":")[0] not in SUPPORTED[a["form_kind"]]:continue
        for shape in shapes(tag):
            if not explicit<=shape:continue
            if any(not shape&set(values) or not (shape&DIMENSIONS[dim])<=set(values)
                   for dim,values in alternatives.items()):continue
            if any(not shape&DIMENSIONS[d] for d in missing):continue
            extra=set()
            for dim in set(missing)|set(alternatives):extra.update(shape&DIMENSIONS[dim])
            tags=sorted(set(a["tags"])|extra)
            key=(identifier,tag,qualifier,tuple(tags))
            candidates[key]={"id":identifier,"tag":tag,"qualifier":qualifier,"candidate_tags":tags}
    values=list(candidates.values())
    ids=sorted({x["id"] for x in values})
    uncovered={dim:sorted(set(allowed)-set().union(*(set(c["candidate_tags"]) for c in values)))
               for dim,allowed in alternatives.items()}
    uncovered={k:v for k,v in uncovered.items() if v}
    if not values:status="constraint_no_compatible_reference"
    elif len(ids)>1:status="constraint_reference_ambiguous"
    elif uncovered:status="constraint_candidates_partial"
    else:status="constraint_candidates_corroborated"
    return {"status":status,"reference_ids":ids,"multiple_reference_ids":len(ids)>1,
            "reference_candidates":values,"uncovered_alternatives":uncovered,
            "source_tags_unchanged":True}


def matches(a, refs, derived_noun=False):
    if a.get("missing_dimensions") or a.get("alternative_dimensions"):
        return constraint_matches(a,refs)
    reason=eligibility(a)
    if reason:return {"status":reason,"reference_ids":[]}
    if not refs:return {"status":"no_exact_lemma_surface","reference_ids":[]}
    explicit=set(a["tags"])&GRAMMAR
    matching=[];partial=[];conflicting=[];unsupported=[]
    for identifier,tag,qualifier in refs:
        if tag.split(":")[0] not in ({"ger"} if derived_noun else SUPPORTED[a["form_kind"]]):continue
        # Qualified SGJP rows and homographic lexemes are retained, not
        # silently promoted to unqualified dictionary truth.
        variants=shapes(tag)
        item={"id":identifier,"tag":tag,"qualifier":qualifier}
        if not variants:
            unsupported.append(item);continue
        for variant in variants:
            contradiction=any(explicit&group and variant&group and not (explicit&group)<=variant for group in DIM)
            if contradiction:
                conflicting.append(item);continue
            if explicit<=variant:
                matching.append(item);break
            if explicit&variant:partial.append(item)
    if matching:status="derived_noun_paradigm_corroborated" if derived_noun else "explicit_dimensions_corroborated";evidence=matching
    elif partial:status="partial_reference_dimensions";evidence=partial
    elif unsupported:status="unmodeled_reference_tag";evidence=unsupported+conflicting
    elif conflicting:status="no_compatible_modeled_analysis";evidence=conflicting
    else:status="no_comparable_reference_pos";evidence=[]
    unique={(r["id"],r["tag"],r["qualifier"]):r for r in evidence}
    ids=sorted({r["id"] for r in unique.values()})
    return {"status":status,"reference_ids":ids,"multiple_reference_ids":len(ids)>1,
            "reference_evidence":list(unique.values())}


def explicit_verb(row):
    """Return a verb only when every sense supplies the same explicit link."""
    links=[]
    for sense in row.get("senses") or []:
        target=sense.get("form_of") or []
        if "noun-from-verb" not in (sense.get("tags") or []) or len(target)!=1 or not target[0].get("word"):
            return None
        links.append(exact(target[0]["word"]))
    return links[0] if links and len(set(links))==1 else None


def verbal_noun_links(source, targets):
    """Bridge only an explicit, unambiguous noun-from-verb relation."""
    found=defaultdict(list)
    for r in records(source,"pl"):
        if r.get("pos")=="noun" and exact(r.get("word")) in targets:
            found[exact(r["word"])].append(explicit_verb(r))
    return {word:rows[0] for word,rows in found.items() if len(rows)==1 and rows[0] is not None}


def iter_analyses(sidecar):
    with sidecar.open(encoding="utf8") as f:
        for line in f:
            row=json.loads(line)
            for a in row["analyses"]:
                yield row["record_order"],a


def outcome_for(a, lookup, bridge):
    outcome=matches(a,lookup(exact(a["target"]),exact(a["surface"])))
    if outcome["status"]=="no_exact_lemma_surface" and a["form_kind"]=="noun form" and bridge:
        candidate=matches(a,lookup(bridge,exact(a["surface"])),derived_noun=True)
        if candidate["status"]=="derived_noun_paradigm_corroborated":
            return {**candidate,"reference_lemma":bridge,"reference_relation":"explicit noun-from-verb; not same lexical identity"}
    return outcome


def run(sidecar,sgjp,output,report,lexical_source=None):
    if output.exists() or report.exists():raise FileExistsError("Use fresh output paths")
    meta=header(sgjp)
    entries=[];wanted=set()
    for ordinal,a in iter_analyses(sidecar):
        entries.append((ordinal,a))
        if eligibility(a) is None:wanted.add((exact(a["target"]),exact(a["surface"])))
    bridges=verbal_noun_links(lexical_source,{exact(a["target"]) for _,a in entries
        if a["form_kind"]=="noun form" and eligibility(a) is None}) if lexical_source else {}
    wanted.update((bridges[exact(a["target"])],exact(a["surface"])) for _,a in entries
                  if a["form_kind"]=="noun form" and exact(a["target"]) in bridges and eligibility(a) is None)
    refs=defaultdict(list);scanned=0
    with gzip.open(sgjp,"rt",encoding="utf8") as f:
        for line in f:
            fields=line.rstrip("\n").split("\t")
            if len(fields)<3:continue
            surface,identifier,tag=fields[:3]
            scanned+=1
            key=(identifier.split(":",1)[0],surface)
            if key in wanted:
                refs[key].append((identifier,tag,fields[4] if len(fields)>4 else ""))
    by_kind=defaultdict(Counter);counts=Counter();multi=0
    with output.open("x",encoding="utf8") as out:
        for ordinal,a in entries:
            outcome=outcome_for(a,lambda l,s:refs.get((l,s),[]),bridges.get(exact(a["target"])))
            counts[outcome["status"]]+=1
            by_kind[a["form_kind"]][outcome["status"]]+=1
            multi+=bool(outcome.get("multiple_reference_ids"))
            out.write(json.dumps({"record_order":ordinal,"analysis":a,**outcome},ensure_ascii=False)+"\n")
    result={"schema":"linguawiki.polish-form-reference-audit.v1","release_ready":False,
            "source_sha256":digest(sidecar),"sgjp_sha256":digest(sgjp),
            "sgjp_dictionary_id":meta["dictionary_id"],"sgjp_rows_scanned":scanned,
            "lexical_source_sha256":digest(lexical_source) if lexical_source else None,"explicit_verbal_noun_bridges":bridges,
            "analyses":len(entries),"unique_eligible_pairs":len(wanted),
            "counts":dict(counts),"by_kind":{k:dict(v) for k,v in by_kind.items()},
            "multiple_reference_ids":multi,"audit_sha256":digest(output),
            "scope":"exact lemma/surface and explicit dimensions; optional explicit verbal-noun bridge and SGJP-attested constraint candidates; not semantic identification or full corpus accuracy"}
    report.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n")
    return result


def run_disk(sidecar,sgjp,output,report,index,lexical_source=None,*,analysis_count=None,record_count=None):
    """Equivalent audit with disk-backed pair/reference indices and streaming analyses.

    The index is disposable. A fresh path prevents accidentally reusing stale
    evidence; original source order is retained explicitly.
    """
    paths=(sidecar,sgjp,output,report,index)+((lexical_source,) if lexical_source else ())
    if len({p.resolve() for p in paths})!=len(paths):raise ValueError("Paths must be distinct")
    if any(p.exists() for p in (output,report,index)):raise FileExistsError("Use fresh output paths")
    meta=header(sgjp)
    db=sqlite3.connect(index)
    try:
        db.executescript("""
        PRAGMA cache_size=-16000;
        PRAGMA temp_store=FILE;
        CREATE TABLE wanted(lemma TEXT,surface TEXT,PRIMARY KEY(lemma,surface)) WITHOUT ROWID;
        CREATE TABLE nouns(lemma TEXT,surface TEXT,PRIMARY KEY(lemma,surface)) WITHOUT ROWID;
        CREATE TABLE bridge(lemma TEXT PRIMARY KEY, n INTEGER NOT NULL,verb TEXT) WITHOUT ROWID;
        CREATE TABLE ref(lemma TEXT,surface TEXT,ord INTEGER,id TEXT,tag TEXT,qualifier TEXT,PRIMARY KEY(lemma,surface,ord)) WITHOUT ROWID;
        """)
        for i,(_,a) in enumerate(track(iter_analyses(sidecar),"SGJP · pares",analysis_count,"análises"),1):
            if eligibility(a) is None:
                pair=(exact(a["target"]),exact(a["surface"]))
                db.execute("INSERT OR IGNORE INTO wanted VALUES (?,?)",pair)
                if a["form_kind"]=="noun form" and lexical_source:
                    db.execute("INSERT OR IGNORE INTO nouns VALUES (?,?)",pair)
            if i%50000==0:db.commit()
        if lexical_source:
            for i,r in enumerate(track(records(lexical_source,"pl"),"SGJP · substantivos verbais",record_count),1):
                if r.get("pos")=="noun" and db.execute("SELECT 1 FROM nouns WHERE lemma=? LIMIT 1",(exact(r["word"]),)).fetchone():
                    db.execute("""INSERT INTO bridge VALUES (?,1,?) ON CONFLICT(lemma)
                                  DO UPDATE SET n=n+1,verb=NULL""",(exact(r["word"]),explicit_verb(r)))
                if i%50000==0:db.commit()
            db.execute("DELETE FROM bridge WHERE n<>1 OR verb IS NULL")
            db.execute("INSERT OR IGNORE INTO wanted SELECT b.verb,n.surface FROM nouns n JOIN bridge b USING(lemma)")
        db.commit()
        from polish_sgjp_acceleration import ExactMatcher,insert_batch
        emit("SGJP · seleção do método de cruzamento")
        matcher=ExactMatcher(db)
        scanned=0;batch=[]
        with closing(compressed_lines(sgjp,"SGJP · índice de formas")) as f:
            for line in f:
                fields=line.rstrip("\n").split("\t")
                if len(fields)<3:continue
                surface,identifier,tag=fields[:3];scanned+=1
                lemma=identifier.split(":",1)[0]
                batch.append((lemma,surface,scanned,identifier,tag,fields[4] if len(fields)>4 else ""))
                if len(batch)==50000:
                    insert_batch(db,matcher,batch);db.commit();batch.clear()
            if batch:insert_batch(db,matcher,batch)
        db.commit();matcher.save()
        del matcher
        def lookup(lemma,surface):
            return db.execute("SELECT id,tag,qualifier FROM ref WHERE lemma=? AND surface=? ORDER BY ord",(lemma,surface)).fetchall()
        by_kind=defaultdict(Counter);counts=Counter();multi=total=0
        with output.open("x",encoding="utf8") as out:
            for ordinal,a in track(iter_analyses(sidecar),"Cruzamento morfológico",analysis_count,"análises"):
                bridge=db.execute("SELECT verb FROM bridge WHERE lemma=?",(exact(a["target"]),)).fetchone()
                outcome=outcome_for(a,lookup,bridge[0] if bridge else None)
                counts[outcome["status"]]+=1;by_kind[a["form_kind"]][outcome["status"]]+=1
                multi+=bool(outcome.get("multiple_reference_ids"));total+=1
                out.write(json.dumps({"record_order":ordinal,"analysis":a,**outcome},ensure_ascii=False)+"\n")
        result={"schema":"linguawiki.polish-form-reference-audit.v1","release_ready":False,
                "source_sha256":digest(sidecar),"sgjp_sha256":digest(sgjp),
                "sgjp_dictionary_id":meta["dictionary_id"],"sgjp_rows_scanned":scanned,
                "lexical_source_sha256":digest(lexical_source) if lexical_source else None,
                "explicit_verbal_noun_bridges":dict(db.execute("SELECT lemma,verb FROM bridge")),
                "analyses":total,"unique_eligible_pairs":db.execute("SELECT count(*) FROM wanted").fetchone()[0],
                "counts":dict(counts),"by_kind":{k:dict(v) for k,v in by_kind.items()},
                "multiple_reference_ids":multi,"audit_sha256":digest(output),
                "scope":"exact lemma/surface and explicit dimensions; optional explicit verbal-noun bridge and SGJP-attested constraint candidates; not semantic identification or full corpus accuracy"}
        report.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n")
        return result
    finally:db.close()


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("sidecar","sgjp","output","report"):p.add_argument(name,type=Path)
    p.add_argument("--lexical-source",type=Path,help="Same edition lexical records; enable explicit verbal-noun reference bridges")
    p.add_argument("--disk-backed",type=Path,help="Fresh disposable SQLite index for bounded-memory scan")
    a=p.parse_args()
    value=run_disk(a.sidecar,a.sgjp,a.output,a.report,a.disk_backed,a.lexical_source) if a.disk_backed else run(a.sidecar,a.sgjp,a.output,a.report,a.lexical_source)
    print(json.dumps(value,ensure_ascii=False,indent=2))
