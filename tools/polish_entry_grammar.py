"""Experimental SGJP tables bound only to existing PL/EN lexical records."""
from collections import Counter, defaultdict
from contextlib import closing
import hashlib
import json
import sqlite3
import zlib

from polish_form_reference_audit import explicit_verb
from polish_progress import track, emit
from polish_reference_paradigms import (Reference, CASES, PERSONS, canonical_json,
    decode_tag, display_tables, exact, sha, table_rows)
from polish_reference_reaudit import grammar_shapes
from polish_sgjp_coverage import readonly

SCHEMA = "linguawiki.entry-grammar.v1"
NOUN = {"noun","name","proper-noun"}
KINDS = {pos:{"subst"} for pos in NOUN}
KINDS.update(verb={"fin","inf","bedzie","cond","impt","praet","winien","imps","pcon","pant","pact","ppas","ger"},
             adj={"adj"}, pron={"ppron12","ppron3","siebie","adj"}, det={"adj"}, num={"num"})
GENDER = {"masculine":{"m1","m2","m3"},"feminine":{"f"},"neuter":{"n"},
          "animal-not-person":{"m2"},"masculine-personal":{"m1"},
          "animate":{"m1","m2"},"inanimate":{"m3"}}
NUMBER = {"singular","plural"}
FEATURES = (NUMBER,set(CASES.values()),set(PERSONS.values()),
            {"present","future","past"},{"imperative","conditional","indicative"},
            {"masculine","feminine","neuter","virile","nonvirile"})
SAMPLES = {"być","znać","znanie","dobry","dom","pies","kobieta","ten","dwa","się"}


def properties(record):
    tags=set(record.get("tags") or ())
    senses=[set(s.get("tags") or ()) for s in record.get("senses",[])
            if s.get("glosses") and not s.get("form_of") and "form-of" not in (s.get("tags") or ())]
    if senses:
        tags.update(set.intersection(*senses))
    return tags


def observed(record):
    """Only inflectional evidence. Skip template names, derivations and the lemma."""
    word=exact(record["word"])
    result=[]
    for f in record.get("forms") or ():
        surface=exact(f.get("form") or "")
        tags=set(f.get("tags") or ())
        if not surface or surface==word or tags & {"table-tags","inflection-template","romanization","error-unrecognized-form"}:
            continue
        groups=[tags & dimension for dimension in FEATURES if tags & dimension]
        if not groups or not (tags & (NUMBER | set(CASES.values()) | set(PERSONS.values()))):
            continue
        for variant in surface.split(" / "):
            if variant and variant!=word and not variant.startswith("-"):
                result.append((variant,groups))
    return result


def supports(pos, tags, rows, evidence):
    if pos in NOUN:
        genders={g for _,tag,_ in rows for g in decode_tag(tag)["raw_dimensions"].get("gender",())}
        for trait in tags & GENDER.keys():
            if trait in {"animate","inanimate"} and "masculine" not in tags:
                continue
            if not genders & GENDER[trait]:
                return None
    if pos=="verb":
        aspects={a for _,tag,_ in rows for a in decode_tag(tag)["dimensions"].get("aspect",())}
        if (tags & {"imperfective","perfective"})-aspects:
            return None
    forms=defaultdict(list)
    for surface,tag,_ in rows:
        if pos=="verb" and decode_tag(tag)["kind"] in {"pact","ppas","ger","pcon","pant","inf"}:
            continue
        forms[exact(surface)].append(tag)
    witnesses=set()
    for surface,groups in evidence:
        if any(all(group & shape for group in groups)
               for tag in forms.get(surface,()) for shape in grammar_shapes(tag)):
            witnesses.add(surface)
    return witnesses


def candidates(ref, title, pos, bridge):
    for ident in ref.ids(title):
        rows=[row for row in ref.rows(ident) if row[1].split(":")[0] in KINDS[pos]
              and decode_tag(row[1])["classification"]=="modeled"]
        if rows:
            yield ident,"direct",rows
    if pos=="noun" and bridge:
        for ident,kind,aspect,polarity in ref.aliases(title,{"ger"}):
            if exact(ident.split(":",1)[0])!=bridge or ref.alias_count(ident,kind,aspect,polarity)!=1:
                continue
            rows=[]
            for row in ref.rows(ident):
                model=decode_tag(row[1])
                raw=model["raw_dimensions"]
                if (model["kind"]==kind and raw.get("polarity")==[polarity]
                        and ".".join(raw.get("aspect",()))==aspect):
                    rows.append(row)
            if rows:
                yield ident,"attested-verbal-noun",rows


def match(ref, record, bridge=None):
    title,pos=exact(record["word"]),(record.get("pos") or "unknown")
    if pos not in KINDS:
        return "out_of_scope",None
    tags=properties(record)
    if "indeclinable" in tags or (pos=="verb" and tags & {"impersonal","reflexive","defective"}):
        return "restricted_usage",None
    evidence=observed(record)
    if len({s for s,_ in evidence})<2:
        return "insufficient_source_forms",None
    available=list(candidates(ref,title,pos,bridge))
    if not available:
        return "no_matching_class",None
    acceptable=[]
    for ident,relation,rows in available:
        witnesses=supports(pos,tags,rows,evidence)
        if witnesses is None or len(witnesses)<2:
            continue
        if pos in NOUN:
            # Do not extend an attested singular-only noun to plural or vice versa.
            numbers=set().union(*(set(f.get("tags") or ()) & NUMBER for f in record.get("forms") or ()))
            if "plural-only" in tags:numbers={"plural"}
            if "singular-only" in tags:numbers={"singular"}
            if len(numbers)==1:
                rows=[row for row in rows if set(decode_tag(row[1])["dimensions"].get("number",()))==numbers]
        if rows:
            acceptable.append((ident,relation,rows,sorted(witnesses)))
    if len(acceptable)>1:
        return "ambiguous",None
    if not acceptable:
        return "insufficient_agreement",None
    return "linked",acceptable[0]


def gap_forms(rows, source_record, related):
    """Fill an empty noun cell only with an explicit Wiktionary number and case.

    Preserve original edition and ordinal. A linked verbal-noun record may
    supply missing evidence only for the same, attested verbal origin.
    """
    occupied=set()
    for _,tag,_ in rows:
        dim=decode_tag(tag)["dimensions"]
        occupied.update((n,c) for n in dim.get("number",()) for c in dim.get("case",()))
    additions=defaultdict(set)
    for ed,ordinal,record in [source_record,*related]:
        for form in record.get("forms") or ():
            tags=set(form.get("tags") or ())
            numbers=tags & NUMBER
            cases=tags & set(CASES.values())
            if len(numbers)!=1 or len(cases)!=1 or tags-(numbers|cases):continue
            n,c=next(iter(numbers)),next(iter(cases))
            surface=exact(form.get("form") or "")
            if (n,c) in occupied or not surface or not surface.isalpha():continue
            if not any(n==value for value,_ in occupied):continue
            additions[n,c,surface].add((ed,ordinal))
    return [[n,c,word,sorted(sources)] for (n,c,word),sources in sorted(additions.items())]


def tables_for(db, record_id):
    row=db.execute("""SELECT p.payload,l.gaps FROM link l JOIN paradigm p ON l.paradigm=p.id
                      WHERE l.record_id=?""",(record_id,)).fetchone()
    if not row:return []
    tables=display_tables(table_rows(json.loads(zlib.decompress(row[0]))))
    for n,c,surface,sources in json.loads(row[1]):
        table=next(t for t in tables if t["table"] in {"noun","verbal-noun"})
        slot=next((x for x in table["cells"] if x["slot"]["number"]==n and x["slot"]["case"]==c),None)
        if slot is None:
            slot={"slot":{"number":n,"case":c},"forms":[]}
            table["cells"].append(slot)
        slot["forms"].append({"form":surface,"evidence":[{"wiktionary":ed,"ordinal":idx} for ed,idx in sources]})
        table["cells"].sort(key=lambda x:(x["slot"]["number"]=="plural",list(CASES.values()).index(x["slot"]["case"])))
    return tables


def bridge_map(source):
    # Form-only records may explain the origin of an existing noun. They
    # never acquire a separate lexical entry or an additional definition.
    links=defaultdict(lambda:defaultdict(list))
    query="""SELECT r.title_id,r.edition,r.ordinal,r.payload FROM record r
             WHERE r.pos='noun' AND r.lexical_senses=0 AND r.form_senses>0
             AND EXISTS(SELECT 1 FROM record x WHERE x.title_id=r.title_id
                        AND x.pos='noun' AND x.lexical_senses>0)"""
    for tid,ed,ordinal,payload in source.execute(query):
        record=json.loads(zlib.decompress(payload))
        verb=explicit_verb(record)
        if verb:links[tid][verb].append((ed,ordinal,{"forms":record.get("forms") or []}))
    return {tid:next(iter(values.items())) for tid,values in links.items() if len(values)==1}


def build(hybrid, index, destination, hybrid_sha):
    if destination.exists():raise FileExistsError(destination)
    counts=Counter()
    reasons=defaultdict(Counter)
    examples=[]
    with closing(readonly(hybrid)) as source, closing(Reference(index)) as ref, closing(sqlite3.connect(destination.resolve().as_uri(),uri=True)) as out:
        if source.execute("SELECT value FROM meta WHERE key='schema'").fetchone()!=("linguawiki.hybrid-staging.v1",):
            raise ValueError("Unknown hybrid schema")
        emit("Verificando vínculos explícitos de substantivos verbais")
        bridges=bridge_map(source)
        out.executescript("""
          PRAGMA foreign_keys=ON;
          CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
          CREATE TABLE paradigm(id INTEGER PRIMARY KEY,identifier TEXT,relation TEXT,payload BLOB NOT NULL);
          CREATE TABLE link(record_id INTEGER PRIMARY KEY,paradigm INTEGER NOT NULL REFERENCES paradigm(id),
                            witnesses INTEGER NOT NULL CHECK(witnesses>=2), gaps TEXT NOT NULL);

        """)
        for k,v in ref.db.execute("SELECT key,value FROM metadata WHERE key IN ('license_notice','dictionary_id','source_sha256')"):
            out.execute("INSERT INTO meta VALUES (?,?)",(k,v))
        out.executemany("INSERT INTO meta VALUES (?,?)",[("schema",SCHEMA),("hybrid_sha256",hybrid_sha),("release_ready","false")])
        stored={}
        supplemental=0
        total=source.execute("SELECT count(*) FROM record WHERE lexical_senses>0").fetchone()[0]
        query="""SELECT r.id,t.id,t.exact_key,r.edition,r.ordinal,r.pos,r.payload
                 FROM record r JOIN title t ON t.id=r.title_id
                 WHERE r.lexical_senses>0 ORDER BY r.id"""
        for rid,tid,title,ed,ordinal,pos,blob in track(source.execute(query),"Vínculos gramaticais",total,"registros"):
            if ed not in {"pl","en"}:raise ValueError("Unexpected source edition")
            record=json.loads(zlib.decompress(blob))
            if exact(record["word"])!=title or (record.get("pos") or "unknown")!=pos:raise ValueError("Source identity mismatch")
            bridge,related=bridges.get(tid,(None,[]))
            reason,binding=match(ref,record,bridge)
            counts[reason]+=1
            reasons[pos][reason]+=1
            sample={"title":title,"edition":ed,"pos":pos,"record":rid,"status":reason}
            if binding:
                ident,relation,rows,witnesses=binding
                payload=zlib.compress(canonical_json(rows).encode(),6)
                identity=(ident,relation,hashlib.sha256(payload).digest())
                if identity not in stored:
                    stored[identity]=out.execute("INSERT INTO paradigm(identifier,relation,payload) VALUES(?,?,?)",
                                                 (ident,relation,payload)).lastrowid
                key=stored[identity]
                gaps=gap_forms(rows,(ed,ordinal,record),related if relation=="attested-verbal-noun" else []) if pos in NOUN else []
                supplemental+=len(gaps)
                out.execute("INSERT INTO link VALUES (?,?,?,?)",(rid,key,len(witnesses),canonical_json(gaps)))
                if title in SAMPLES:
                    sample.update(identifier=ident,relation=relation,witnesses=witnesses[:5],
                                  tables=tables_for(out,rid))
            if title in SAMPLES:examples.append(sample)
        out.commit()
        emit("Verificando vínculos e integridade do índice")
        if sum(counts.values())!=total:raise ValueError("Missing source records")
        out.execute("ATTACH DATABASE ? AS original",(hybrid.resolve().as_uri()+"?mode=ro&immutable=1",))
        invalid=out.execute("""SELECT count(*) FROM link l LEFT JOIN original.record r ON l.record_id=r.id
                               WHERE r.id IS NULL OR r.lexical_senses<=0 OR r.edition NOT IN ('pl','en')""").fetchone()[0]
        if invalid or out.execute("PRAGMA foreign_key_check").fetchall() or out.execute("PRAGMA main.integrity_check").fetchone()!=("ok",):
            raise ValueError("Invalid grammar index")
        linked=out.execute("SELECT count(DISTINCT r.title_id) FROM link l JOIN original.record r ON l.record_id=r.id").fetchone()[0]
        by_edition=dict(out.execute("SELECT r.edition,count(*) FROM link l JOIN original.record r ON l.record_id=r.id GROUP BY r.edition"))
        paradigms=out.execute("SELECT count(*) FROM paradigm").fetchone()[0]
        if sum(by_edition.values())!=counts["linked"]:raise ValueError("Link count mismatch")
    return {"schema":SCHEMA,"release_ready":False,"hybrid_sha256":hybrid_sha,"ref_sha256":sha(index),
            "records_examined":total,"counts":dict(counts),"by_class":dict(reasons),
            "linked_titles":linked,"linked_records_by_edition":by_edition,"shared_paradigms_stored":paradigms,
            "additional_form_cells":supplemental,"invalid_links":invalid,"independent_sgjp_entries":0,"bytes":destination.stat().st_size,
            "database_sha256":sha(destination),"examples":examples}
