#!/usr/bin/env python3
"""Deterministic stage 4: normalize attested constructions, recover corroborated nominal cells.
The input is the stage-3 enriched stream and matching report. No network, GPU,
or AI is required; the supplementary original English export remains authoritative.
"""
import argparse
from collections import Counter, defaultdict
import gzip
import json
from pathlib import Path
import sqlite3
import tempfile
import time

from build_dictionary_pack import records, real_senses, file_checksum
from polish_morphology import english_polish_records, grammar, surfaces
from polish_quality import PERSON, NUMBER, GENDER, NONFINITE, agreement_gender, verb_assessment, tally
from polish_declension import CASES, NUMBERS, GENDERS, POSITIONS, tags as ntags, parts, eligible

CASES, NUMBERS, GENDERS = map(set,(CASES,NUMBERS,GENDERS))
DEGREE={"comparative","superlative"}
ALL_PERSON=set(PERSON)
ALL_NUMBER=set(NUMBER)


def compound_gender(surface,t):
    """Conditional with agreeing inflected auxiliary and l-participle."""
    if "conditional" not in t or len(t&PERSON)!=1 or len(t&NUMBER)!=1:
        return None
    words=surface.split()
    if len(words)==3 and words[-1] in {"się","sobie"}:
        words.pop()
    if len(words)!=2:return None
    p=next(iter(t&PERSON))
    suffix=({"first-person":"bym","second-person":"byś","third-person":"by"} if "singular" in t
            else {"first-person":"byśmy","second-person":"byście","third-person":"by"})[p]
    stems=({"był":"masculine","była":"feminine","było":"neuter"} if "singular" in t
           else {"byli":"virile","były":"nonvirile"})
    auxiliary=next((g for stem,g in stems.items() if words[0]==stem+suffix),None)
    ending=({"ł":"masculine","ła":"feminine","ło":"neuter"} if "singular" in t
            else {"li":"virile","ły":"nonvirile"})
    participle=next((g for s,g in ending.items() if len(words[1])>len(s) and words[1].endswith(s)),None)
    return auxiliary if auxiliary==participle else None


def normalize_verb(surface, raw, table):
    """Return tags and explicit rule origins; only clean known table artifacts."""
    t=set(raw); out=set(t); origins=[]
    words=surface.split()
    if words and words[-1] in {"się","sobie"}:words.pop()
    w=words[-1] if words else ""
    if table and t&PERSON==ALL_PERSON and t&NUMBER==ALL_NUMBER and (
        ("impersonal" in t and "past" in t and w.endswith(("no","to"))) or
        t&{"infinitive","gerund","noun-from-verb"} or
        "participle" in t and "adverbial" in t):
        out-=PERSON|NUMBER
        origins.append("rule:pl_table_spanning_nonfinite_or_impersonal_v1")
    if table and "participle" in t and "adverbial" not in t and t&PERSON==ALL_PERSON:
        out-=PERSON
        origins.append("rule:pl_adjectival_participle_no_person_v1")
        if "past" in t and not t&{"active","passive"} and w.endswith(("ny","na","ne","ni","ty","ta","te","ci")):
            out.add("passive")
            origins.append("rule:pl_passive_past_participle_v1")
        # The source table contains nominative-like examples, not a complete
        # participle declension. Do not assume case. Gender is inferred only
        # for explicitly single-number rows with known adjectival subtype.
        if len(out&NUMBER)==1 and not out&GENDER and out&{"active","passive"}:
            if "singular" in out:
                g=next((g for s,g in (("a","feminine"),("e","neuter"),("y","masculine"),("i","masculine")) if w.endswith(s)),None)
            else:
                g=next((g for s,g in (("i","virile"),("y","virile"),("e","nonvirile")) if w.endswith(s)),None)
            if g:
                out.add(g); origins.append("rule:pl_adjectival_participle_agreement_v1")
        # Active -ący and -ące are syncretic across singular/plural.
        if out&NUMBER==ALL_NUMBER and "active" in out and not out&GENDER:
            if w.endswith("ący"):
                # Do not encode the cross-product masculine/plural as tags.
                # Keep the explicit syncretism and audit unresolved gender.
                pass
    if not out&GENDER:
        g=compound_gender(surface,out)
        if g:
            out.add(g); origins.append("rule:pl_compound_conditional_agreement_v1")
        elif table and "sobie" in surface.split()[-1:]:
            g=agreement_gender(surface.rsplit(" ",1)[0],out)
            if g:
                out.add(g); origins.append("rule:pl_reflexive_dative_agreement_v1")
    return (list(raw) if out==t else [x for x in raw if x in out]+sorted(out-t)),origins


def assessment(surface,raw):
    t=set(raw)
    if t&NONFINITE:
        missing=[]; conflicts=[]; na=["person"]
        if t&PERSON:conflicts.append("nonfinite_person")
        if "participle" in t:
            if "adverbial" in t:
                category="adverbial_participle"
                if not t&{"contemporary","anterior","past","present"}:missing.append("relative_tense")
                na+=["number","gender","case"]
                if t&NUMBER:conflicts.append("adverbial_number")
            else:
                category="adjectival_participle"
                if not t&{"active","passive"}:missing.append("voice")
                if not t&NUMBER:missing.append("number")
                if not t&GENDER:missing.append("gender")
                if not t&CASES:missing.append("case")
        elif t&{"gerund","noun-from-verb"}:
            category="verbal_noun"
            # Lemma citation, not an asserted case/number paradigm.
            na+=["finite_tense","finite_gender"]
        else:
            category="infinitive"
            na+=["number","gender","case"]
        return {"category":category,"missing":missing,"conflicts":conflicts,"not_applicable":na}
    a=verb_assessment(surface,raw)
    inferred=compound_gender(surface,t)
    if inferred and t&GENDER and inferred not in t:
        a["conflicts"].append("compound_gender_disagreement")
    return a


def degree_markers(forms):
    """Label only contiguous case rows following an explicit degree marker
    and matching nominative anchor in the same source sense group."""
    out=[dict(x) for x in forms]
    changes=[]
    i=0
    while i<len(out):
        f=out[i]; t=set(f.get("tags") or [])
        marker=t&DEGREE
        if len(marker)==1 and not t&CASES and i+1<len(out):
            anchor=out[i+1]; at=set(anchor.get("tags") or [])
            sense=f.get("sense_index")
            if sense and anchor.get("sense_index")==sense and anchor.get("form")==f.get("form") and {"nominative","singular","masculine"}<=at:
                degree=next(iter(marker)); j=i+1
                while j<len(out):
                    row=out[j]; tags=set(row.get("tags") or [])
                    if row.get("sense_index")!=sense or not tags&CASES or tags&DEGREE-{degree}:break
                    if degree not in tags:
                        row["tags"]=list(row.get("tags") or [])+[degree];changes.append(j)
                    j+=1
                i=j;continue
        i+=1
    return out,changes


def cell_keys(pos,form):
    t=ntags(form.get("tags"))
    if not eligible(form) or t&DEGREE or any(str(x).startswith("error-") for x in form.get("tags") or []):return set()
    c=t&CASES;n=t&NUMBERS;g=t&GENDERS
    if len(n)!=1 or not c:return set()
    if pos=="adj" or pos in {"pron","det"} and g:
        if not g or len(c)>1 and len(g)>1:return set()
        # A single explicitly tagged case can be shared by several genders.
    else:g={"-"}
    return {(case,next(iter(n)),gender) for case in c for gender in g}


def cells(pos,forms):
    result=defaultdict(set)
    for f in forms:
        for key in cell_keys(pos,f):
            result[key].update(parts(f.get("form")))
    return result


def restore_cells(pos,primary,reference):
    """Unique same-POS records, single primary paradigm, >=3 corroborating
    slots, no disjoint overlapping spellings. Only import attested secondary
    rows whose entire cell set is absent; never overwrite a form.
    """
    if not primary or not reference:return [],"no_table"
    if len({f.get("sense_index") for f in primary if cell_keys(pos,f) and f.get("sense_index")})>1:
        return [],"multiple_primary_sense_groups"
    a,b=cells(pos,primary),cells(pos,reference)
    overlap=a.keys()&b.keys()
    if len(overlap)<3:return [],"insufficient_overlap"
    if any(not a[key]&b[key] for key in overlap):return [],"different_paradigm"
    candidates=[]
    # Avoid importing an ambiguous alternative spelling. Preserve full tags
    # and qualifiers for a unique single-source cell; no synthetic strings.
    for f in reference:
        keys=cell_keys(pos,f)
        raw=set(f.get("tags") or [])
        if not keys or keys&a.keys() or len(parts(f.get("form")))!=1 or any(ch.isdigit() for ch in f["form"]):continue
        if raw&{"table-tags","inflection-template","romanization","archaic","obsolete","rare","alternative-of","comparative","superlative"}:continue
        if any(len(b[k])!=1 for k in keys):continue
        if pos=="adj" and any(k[0]=="accusative" and k[1]=="singular" and k[2]=="masculine" for k in keys):
            # The coarse slot does not distinguish animacy; leave for review.
            continue
        candidates.append({"form":f["form"],"tags":list(f.get("tags") or [])})
    unique={json.dumps(f,sort_keys=True,ensure_ascii=False):f for f in candidates}
    return list(unique.values()),"corroborated"



def restore_adjective_identity(lemma, primary, reference):
    """The regular masculine citation form equals nominative/vocative and
    inanimate accusative. Require attested inanimate accusative in EN, a
    corroborated same-sense paradigm, and paired fem/neuter nom/voc in PL.
    Do not use error-tagged reference rows or override explicit local cells.
    """
    if not lemma.endswith(("y","i")) or " " in lemma:return []
    a=cells("adj",primary); b=cells("adj",reference)
    overlap=a.keys()&b.keys()
    if len(overlap)<6 or any(not a[k]&b[k] for k in overlap):return []
    if len({f.get("sense_index") for f in primary if cell_keys("adj",f) and f.get("sense_index")})!=1:return []
    if not all(a.get((case,"singular","masculine")) for case in ("genitive","dative")):return []
    if not all(a.get(("nominative","singular",g)) and a[("nominative","singular",g)]==a.get(("vocative","singular",g)) for g in ("feminine","neuter")):return []
    def has(f, shape):
        return not set(f.get("tags") or [])&DEGREE and not any(str(x).startswith("error-") for x in f.get("tags") or []) and shape<=set(f.get("tags") or [])
    base={"masculine","singular"}
    acc=base|{"accusative","inanimate"}
    if not any(f.get("form")==lemma and has(f,acc) for f in reference):return []
    result=[]
    for case in ("nominative","vocative","accusative"):
        shape=base|{case}
        if case=="accusative":shape.add("inanimate")
        # A local accusative without explicit animacy is ambiguous: don't alter.
        if any(has(f,shape) or case=="accusative" and has(f,base|{case}) and not set(f.get("tags") or [])&{"animate","inanimate"} for f in primary):continue
        result.append({"form":lemma,"tags":sorted(shape)})
    return result

def run(primary, prior, secondary, output, audit, report, cache=None):
    start=time.monotonic()
    previous=json.loads(prior.read_text())
    if previous.get("prototype")!=2 or previous.get("release_ready") is not False or file_checksum(primary)!=previous.get("output_sha256"):
        raise ValueError("Stage 3 input/report hash mismatch")
    if file_checksum(secondary)!=previous["secondary"]["sha256"]:
        raise ValueError("Secondary source differs from stage 3")
    if any(p.exists() for p in (output,audit,report)):raise FileExistsError("Use fresh output paths")
    if len({p.resolve() for p in (primary,prior,secondary,output,audit,report)})!=6:raise ValueError("Paths must be distinct")
    stats=Counter(); before=Counter();after=Counter();nc=Counter(); by_pos=defaultdict(Counter)
    with tempfile.TemporaryDirectory(prefix="pl-stage4-") as root, sqlite3.connect(Path(root)/"refs.sqlite") as db:
        db.executescript("""
        CREATE TABLE wanted(pos TEXT, lemma TEXT, n INTEGER, PRIMARY KEY(pos,lemma)) WITHOUT ROWID;
        CREATE TABLE ref(pos TEXT, lemma TEXT, n INTEGER, forms TEXT, PRIMARY KEY(pos,lemma)) WITHOUT ROWID;
        CREATE TABLE links(pos TEXT, lemma TEXT, form TEXT, tags TEXT, PRIMARY KEY(pos,lemma,form,tags)) WITHOUT ROWID;
        """)
        for r in records(primary,"pl"):
            if r.get("pos") in POSITIONS and real_senses(r):
                db.execute("INSERT INTO wanted VALUES(?,?,1) ON CONFLICT(pos,lemma) DO UPDATE SET n=n+1",(r["pos"],r["word"]))
            if r.get("pos") in {"pron","det","num"}:
                for sense in r.get("senses") or []:
                    targets=sense.get("form_of") or []
                    form={"form":r["word"],"tags":sense.get("tags") or []}
                    if len(targets)==1 and cell_keys(r["pos"],form):
                        db.execute("INSERT OR IGNORE INTO links VALUES(?,?,?,?)",
                                   (r["pos"],targets[0]["word"],r["word"],json.dumps(form["tags"])))
        db.commit(); indexed=time.monotonic()
        # Optional derived cache is strictly verified by its own manifest and
        # original hash. The default is the full authoritative export.
        src=secondary
        if cache:
            manifest=json.loads(Path(str(cache)+".json").read_text())
            if manifest["source_sha256"]!=previous["secondary"]["sha256"] or manifest["cache_sha256"]!=file_checksum(cache):
                raise ValueError("Derived Polish cache hash mismatch")
            src=cache
        for r in english_polish_records(src):
            if r.get("pos") not in POSITIONS or not real_senses(r) or not r.get("forms"):continue
            pos,lemma=r["pos"],r["word"]
            if not db.execute("SELECT 1 FROM wanted WHERE pos=? AND lemma=? AND n=1",(pos,lemma)).fetchone():continue
            fs=r["forms"]
            if not cells(pos,fs):continue
            db.execute("INSERT INTO ref VALUES(?,?,1,?) ON CONFLICT(pos,lemma) DO UPDATE SET n=n+1",
                       (pos,lemma,json.dumps(fs,ensure_ascii=False,separators=(",",":"))))
        db.commit(); reference_ready=time.monotonic()
        def emit(f,info):f.write(json.dumps(info,ensure_ascii=False,separators=(",",":"))+"\n")
        with gzip.open(output,"wt",encoding="utf8",compresslevel=3) as out,gzip.open(audit,"wt",encoding="utf8",compresslevel=3) as log:
            for index,r in enumerate(records(primary,"pl"),1):
                pos,lemma=r.get("pos"),r["word"];stats["records"]+=1
                if pos=="verb":
                    def apply(obj,surface,location,table):
                        raw=obj.get("tags") or []
                        tally(before,assessment(surface,raw))
                        new,origins=normalize_verb(surface,raw,table)
                        tally(after,assessment(surface,new))
                        if new!=raw:
                            obj["tags"]=new
                            stats["verb_rows_changed"]+=1
                            for origin in origins:stats[origin]+=1
                            emit(log,{"pos":pos,"lemma":lemma,"surface":surface,"location":location,"before":raw,"after":new,"sources":origins})
                    if real_senses(r):
                        for i,f in enumerate(r.get("forms") or []):
                            if set(f.get("tags") or [])&{"table-tags","inflection-template"} or not surfaces(f.get("form")):continue
                            apply(f,f["form"],f"{index}:forms:{i}",True)
                    for i,s in enumerate(r.get("senses") or []):
                        if len(s.get("form_of") or [])==1:apply(s,lemma,f"{index}:senses:{i}",False)
                if pos in POSITIONS and real_senses(r):
                    forms=r.get("forms") or []
                    if pos=="adj":
                        forms,changes=degree_markers(forms)
                        for i in changes:
                            stats["adjective_degree_rows"]+=1
                            emit(log,{"pos":pos,"lemma":lemma,"surface":forms[i]["form"],"location":f"{index}:forms:{i}","after":forms[i]["tags"],"sources":["rule:pl_explicit_degree_marker_v1"]})
                    reference=db.execute("SELECT n, forms FROM ref WHERE pos=? AND lemma=?",(pos,lemma)).fetchone()
                    if reference and reference[0]==1:
                        refs=json.loads(reference[1]);a=cells(pos,forms); b=cells(pos,refs)
                        anchor=forms
                        if not a and pos in {"pron","det","num"}:
                            anchor=[{"form":surface,"tags":json.loads(raw)} for surface,raw in db.execute(
                                "SELECT form,tags FROM links WHERE pos=? AND lemma=?",(pos,lemma))]
                        additions,status=restore_cells(pos,anchor,refs)
                        if not a and additions:
                            # Copy anchored cells too only when explicit reference
                            # corroborates exactly the same surface and dimensions.
                            for f in anchor:
                                keys=cell_keys(pos,f)
                                if keys and all(f["form"] in b.get(k,set()) for k in keys):additions.append(f)
                            status="corroborated_form_of_anchors"
                        forms=forms+additions
                        identities=restore_adjective_identity(lemma,forms,refs) if pos=="adj" else []
                        for f in identities:
                            stats["adjective_identity_rows"]+=1
                            emit(log,{"pos":pos,"lemma":lemma,"surface":f["form"],"location":f"{index}:restored","after":f["tags"],"sources":["rule:pl_adjective_identity_v1","en:attested_inanimate_accusative"]})
                        forms=forms+identities
                        c=cells(pos,forms)
                        for key,value in (("comparable_records",1),("reference_cells",len(b)),("missing_before",len(b.keys()-a.keys())),("missing_after",len(b.keys()-c.keys())),("added_rows",len(additions)+len(identities)),("status:"+status,1)):
                            nc[key]+=value;by_pos[pos][key]+=value
                        for f in additions:emit(log,{"pos":pos,"lemma":lemma,"surface":f["form"],"location":f"{index}:restored","after":f["tags"],"sources":["en:unique_corroborated_nominal_table"]})
                    else:nc["no_unique_reference"]+=1
                    if forms:r["forms"]=forms
                emit(out,r)
    result={"prototype":3,"scope":"Stage 4 on verified stage 3 stream; experimental","primary":previous["primary"],"secondary":previous["secondary"],
            "previous_output_sha256":previous["output_sha256"],"previous_report_sha256":file_checksum(prior),"output_sha256":file_checksum(output),"audit_sha256":file_checksum(audit),
            "release_ready":False,"counts":dict(stats),"quality_v3":{"before":dict(before),"after":dict(after),"nominal_coverage":dict(nc),"nominal_by_pos":{k:dict(v) for k,v in by_pos.items()}},
           "timing_seconds":{"primary_index":round(indexed-start,2),"secondary_index":round(reference_ready-indexed,2),"transform":round(time.monotonic()-reference_ready,2)}}
    report.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n")
    return result


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for key in ("primary","prior","secondary","output","audit","report"):p.add_argument("--"+key,type=Path,required=True)
    p.add_argument("--cache",type=Path)
    a=p.parse_args()
    print(json.dumps(run(**vars(a)),ensure_ascii=False,indent=2))
