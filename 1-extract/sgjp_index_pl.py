#!/usr/bin/env python3
"""Compact independent SGJP paradigm reference for the direct Polish dictionary.

Lexeme IDs and raw rows remain separate from Wiktionary sense identities.
Decode tag positions once per distinct tag. Derived headwords are anchored
in SGJP's attested nominative forms, never in guessed spelling suffixes.
"""
from __future__ import annotations

from progress_display import CounterProgress, emit
from collections import Counter
from contextlib import closing
from functools import lru_cache
import gzip
import hashlib
import itertools
import json
from pathlib import Path
import sqlite3
import time
import unicodedata
import zlib

SCHEMA = "linguawiki.sgjp-paradigms.v1"
CASES = dict(zip("nom gen dat acc inst loc voc".split(),
                 "nominative genitive dative accusative instrumental locative vocative".split()))
NUMBERS = {"sg": "singular", "pl": "plural"}
PERSONS = {"pri": "first-person", "sec": "second-person", "ter": "third-person"}
GENDERS = {"m1": "masculine-personal", "m2": "masculine-animate", "m3": "masculine-inanimate",
           "f": "feminine", "n": "neuter"}
ASPECTS = {"imperf": "imperfective", "perf": "perfective"}
DEGREES = {"pos": "positive", "com": "comparative", "sup": "superlative"}
VALUES = {"number": NUMBERS, "case": CASES, "gender": GENDERS, "person": PERSONS,
          "aspect": ASPECTS, "degree": DEGREES, "polarity": {"aff":"affirmative","neg":"negative"},
          "accent": {"akc":"accented","nakc":"unaccented"},
          "after_preposition": {"praep":"after-preposition","npraep":"not-after-preposition"},
          "government": {"congr":"agreement","rec":"government"},
          "collectivity": {"col":"collective","ncol":"noncollective","pt":"pluralia-tantum"},
          "agglutination": {"agl":"agglutinative","nagl":"nonagglutinative"},
          "vocalicity": {"wok":"vocalic","nwok":"nonvocalic"},
          "punctuation": {"pun":"with-period","npun":"without-period"}}
NOM = ("number","case","gender")
FINITE = ("number","person","aspect")
DECLINE = {"subst":"noun","depr":"deprecative","adj":"adjective",
           "pact":"active-participle","ppas":"passive-participle","ger":"verbal-noun",
           "num":"numeral","ppron12":"personal-pronoun","ppron3":"personal-pronoun",
           "siebie":"reflexive-pronoun"}
SIMPLE = {"inf":"infinitive","imps":"impersonal-past","pcon":"contemporaneous-adverbial-participle",
          "pant":"anterior-adverbial-participle","adja":"adjectival-compound-form",
          "adjc":"short-adjective","adjp":"postprepositional-adjective",
          "pacta":"adverbial-adjectival-participle","numcomp":"numeral-compound-form",
          "aglt":"agglutinative-clitic","adv":"adverb","pred":"predicative",
          "prep":"preposition","conj":"conjunction","comp":"subordinating-conjunction",
          "interj":"interjection","part":"particle","frag":"phrase-fragment","brev":"abbreviation"}
# Schema for the SGJP distribution; optional categories appear only at the end.
# Source specification: https://download.sgjp.pl/morfeusz/Morfeusz2.pdf tables 1–2.
PATTERNS = {
    "subst":[NOM,NOM+("collectivity",)], "depr":[NOM],
    "adj":[NOM+("degree",)], "pact":[NOM+("aspect","polarity")],
    "ppas":[NOM+("aspect","polarity")], "ger":[NOM+("aspect","polarity")],
    "num":[NOM+("government",),NOM+("government","collectivity")],
    "ppron12":[NOM+("person",),NOM+("person","accent")],
    "ppron3":[NOM+("person","accent","after_preposition")],
    "siebie":[("case",)], "fin":[FINITE], "bedzie":[FINITE], "impt":[FINITE],
    "praet":[("number","gender","aspect"),("number","gender","aspect","agglutination"),
             ("number","gender","person","aspect")],
    "cond":[("number","gender","person","aspect")],
    "winien":[("number","gender","aspect"),("number","gender","person","aspect")],
    "inf":[("aspect",)], "imps":[("aspect",)], "pcon":[("aspect",)], "pant":[("aspect",)],
    "aglt":[FINITE+("vocalicity",)], "adjp":[("case",)], "adv":[(),("degree",)],
    "prep":[("case",),("case","vocalicity")], "part":[(),("vocalicity",)],
    "brev":[("punctuation",)]
}
for k in ("adja","adjc","pacta","numcomp","pred","conj","comp","interj","frag"):
    PATTERNS[k]=[()]
ORDER = ("present","future","nonpast","past","conditional","imperative","modal-present",
         "past-stem","modal-stem","infinitive","impersonal-past",
         "contemporaneous-adverbial-participle","anterior-adverbial-participle",
         "active-participle","passive-participle","verbal-noun","noun","adjective",
         "personal-pronoun","reflexive-pronoun","numeral","deprecative")
VERBAL = {"fin","bedzie","impt","praet","cond","winien","inf","imps","pact","ppas","ger",
          "pant","pcon","aglt","pacta"}
TABLE_POS = {"verb":VERBAL,"noun":{"subst","depr"},"name":{"subst","depr"},
             "proper-noun":{"subst","depr"},"adj":{"adj","adja","adjc","adjp"},
             "pron":{"ppron12","ppron3","siebie","adj"},"det":{"adj"},
             "num":{"num","numcomp"},"adv":{"adv"}}


def exact(s):
    return unicodedata.normalize("NFC",s)


def canonical_json(obj):
    return json.dumps(obj,ensure_ascii=False,separators=(",",":"),sort_keys=True)


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


@lru_cache(maxsize=2048)
def decode_tag(tag):
    fields=tag.split(":")
    kind=fields[0]
    for pattern in PATTERNS.get(kind,[]):
        if len(pattern)!=len(fields)-1:continue
        raw={key:part.split(".") for key,part in zip(pattern,fields[1:])}
        if any(not all(code in VALUES[key] for code in vals) or len(set(vals))!=len(vals)
               for key,vals in raw.items()):continue
        dim={key:[VALUES[key][code] for code in vals] for key,vals in raw.items()}
        table=DECLINE.get(kind,SIMPLE.get(kind))
        if kind=="fin":
            table="present" if raw["aspect"]==["imperf"] else "future" if raw["aspect"]==["perf"] else "nonpast"
        if kind=="bedzie":table="future"
        if kind=="impt":table="imperative"
        if kind=="praet":table="past" if "person" in raw else "past-stem"
        if kind=="cond":table="conditional"
        if kind=="winien":table="modal-present" if "person" in raw else "modal-stem"
        return {"kind":kind,"table":table,"raw_dimensions":raw,"dimensions":dim,
                "classification":"modeled"}
    return {"kind":kind,"table":None,"raw_dimensions":{},"dimensions":{},"classification":"unmodeled"}


def cells(tag):
    """Display cells from attested SGJP alternatives, retaining raw tag per cell.

    Never invent person for a past stem, number for impersonal, or gender
    for a present/future/imperative. Preserve noun gender subtypes.
    """
    desc=decode_tag(tag)
    if desc["classification"]!="modeled":return []
    dim=desc["dimensions"]
    result=[]
    for values in itertools.product(*(dim[key] for key in dim)):
        cell=dict(zip(dim,values))
        if desc["table"] in {"past","past-stem","conditional","modal-present","modal-stem"} and "gender" in cell:
            gender=cell["gender"]
            if cell["number"]=="plural":
                cell["gender"]="virile" if gender=="masculine-personal" else "nonvirile"
            elif gender.startswith("masculine-"):cell["gender"]="masculine"
        # The raw aspect alternatives express biaspectuality. Keep both
        # as one explicit constraint instead of duplicating tense cells.
        if len(dim.get("aspect",[]))>1:cell["aspect"]="biaspectual"
        if cell not in result:result.append(cell)
    return result


def alias_key(surface,tag):
    """Canonical derived headword directly attested as nominative singular."""
    d=decode_tag(tag);k=d["kind"];r=d["raw_dimensions"]
    if k not in {"pact","ppas","ger"} or r.get("number")!=["sg"] or "nom" not in r.get("case",[]):return None
    if k=="ger" and r.get("gender")!=["n"]:return None
    if k!="ger" and not set(r.get("gender",[]))&{"m1","m2","m3"}:return None
    return exact(surface),k,".".join(r["aspect"]),r["polarity"][0]


def read_header(stream):
    lines=[]
    for line in stream:
        lines.append(line.rstrip("\n"))
        if line.rstrip("\n")=="#</COPYRIGHT>":break
        if len(lines)>100:raise ValueError("Invalid SGJP header")
    if not lines or not lines[0].startswith("#!DICT-ID pl.sgjp.") or lines[-1]!="#</COPYRIGHT>":
        raise ValueError("Invalid SGJP header")
    return lines[0].split(" ",1)[1],"\n".join(lines[2:-1])


def build_reference(sgjp,output,*,progress=False,row_count=None):
    """Create one small compressed index, retaining all source rows."""
    if output.exists():raise FileExistsError(output)
    begin=time.monotonic();counts=Counter();total=0;segments=0;previous=None;rows=[];aliases=set()
    source_rows=hashlib.sha256()
    with closing(sqlite3.connect(output)) as db:
        db.executescript("""
        PRAGMA journal_mode=DELETE;
        PRAGMA synchronous=NORMAL;
        CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT);
        CREATE TABLE segment(seq INTEGER PRIMARY KEY,identifier TEXT NOT NULL,lemma TEXT NOT NULL,
                             count INTEGER NOT NULL,payload BLOB NOT NULL);
        CREATE TABLE tag(raw TEXT PRIMARY KEY,count INTEGER NOT NULL,model TEXT NOT NULL) WITHOUT ROWID;
        CREATE TABLE alias(derived TEXT,identifier TEXT,kind TEXT,aspect TEXT,polarity TEXT,
                           PRIMARY KEY(derived,identifier,kind,aspect,polarity)) WITHOUT ROWID;
        """)
        def flush():
            nonlocal segments
            if not rows:return
            segments+=1
            db.execute("INSERT INTO segment VALUES (?,?,?,?,?)",
                       (segments,previous,exact(previous.split(":",1)[0]),len(rows),
                        zlib.compress(canonical_json(rows).encode(),6)))
            db.executemany("INSERT OR IGNORE INTO alias VALUES (?,?,?,?,?)",
                           ((word,previous,k,a,p) for word,k,a,p in sorted(aliases)))
            rows.clear();aliases.clear()
            if segments%10000==0:db.commit()
        if progress: meter=CounterProgress("SGJP · indexação",row_count,"linhas")
        with gzip.open(sgjp,"rt",encoding="utf-8") as stream:
            dictionary_id,license_text=read_header(stream)
            for line in stream:
                if not line.strip():continue
                fields=line.rstrip("\n").split("\t")
                if len(fields)<3:raise ValueError("Malformed SGJP row")
                surface,identifier,tag=fields[:3]
                source_rows.update(canonical_json(fields).encode()+b"\n")
                if identifier!=previous:
                    flush();previous=identifier
                # Include every trailing field, not just usage qualifier.
                rows.append([surface,tag,fields[3:]])
                counts[tag]+=1;total+=1
                if progress and total%10000==0:meter.update(total)
                alias=alias_key(surface,tag)
                if alias:aliases.add(alias)
            flush()
        if row_count is not None and total!=row_count:raise ValueError("Unexpected SGJP source count")
        if progress:
            meter.update(total,force=True)
            emit("SGJP · índices e integridade")
        db.executemany("INSERT INTO tag VALUES (?,?,?)",
                       ((tag,n,canonical_json(decode_tag(tag))) for tag,n in sorted(counts.items())))
        db.executemany("INSERT INTO metadata VALUES (?,?)",[
            ("schema",SCHEMA),("dictionary_id",dictionary_id),("license_notice",license_text),
            ("source_sha256",sha(sgjp))])
        db.executescript("""
        CREATE INDEX segment_lemma ON segment(lemma,identifier,seq);
        CREATE INDEX segment_id ON segment(identifier,seq);
        CREATE INDEX alias_origin ON alias(identifier,kind,aspect,polarity,derived);
        """)
        db.commit()
        if db.execute("PRAGMA integrity_check").fetchone()[0]!="ok":raise ValueError("Reference index integrity failed")
        count=db.execute("SELECT sum(count) FROM segment").fetchone()[0]
        if count!=total:raise ValueError("Reference row count mismatch")
        # Independently decode every compressed segment and count its rows.
        if progress: meter=CounterProgress("SGJP · conferência",total,"linhas")
        verified=0;roundtrip=hashlib.sha256()
        for identifier,count,payload in db.execute("SELECT identifier,count,payload FROM segment ORDER BY seq"):
            decoded=json.loads(zlib.decompress(payload))
            if len(decoded)!=count:raise ValueError("Reference payload count mismatch")
            for surface,tag,extra in decoded:
                roundtrip.update(canonical_json([surface,identifier,tag,*extra]).encode()+b"\n")
            verified+=count
            if progress and verified//10000!=(verified-count)//10000:meter.update(verified)
        if progress:meter.update(verified,force=True)
        if verified!=total or roundtrip.digest()!=source_rows.digest():raise ValueError("Reference roundtrip mismatch")
        result={"schema":SCHEMA,"dictionary_id":dictionary_id,"source_sha256":sha(sgjp),
                "rows":total,"lexeme_ids":db.execute("SELECT count(DISTINCT identifier) FROM segment").fetchone()[0],
                "segments":segments,"derived_aliases":db.execute("SELECT count(*) FROM alias").fetchone()[0],
                "distinct_tags":len(counts),
                "unmodeled_tags":{t:n for t,n in sorted(counts.items()) if decode_tag(t)["classification"]!="modeled"},
                "rows_roundtripped":verified,"row_stream_sha256":roundtrip.hexdigest(),
                "integrity":"ok","license_notice":license_text}
    result.update({"bytes":output.stat().st_size,"database_sha256":sha(output),"elapsed_seconds":round(time.monotonic()-begin,3)})
    return result


class Reference:
    def __init__(self,path):
        self.db=sqlite3.connect(path.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)
        if self.db.execute("SELECT value FROM metadata WHERE key='schema'").fetchone()!=(SCHEMA,):
            self.db.close();raise ValueError("Unexpected reference schema")
        self.rows=lru_cache(maxsize=1024)(self._rows)

    def close(self):
        self.rows.cache_clear()
        self.db.close()

    def ids(self,lemma):
        return [r[0] for r in self.db.execute("SELECT DISTINCT identifier FROM segment WHERE lemma=? ORDER BY identifier",(exact(lemma),))]

    def _rows(self,identifier):
        return [row for payload, in self.db.execute("SELECT payload FROM segment WHERE identifier=? ORDER BY seq",(identifier,))
                for row in json.loads(zlib.decompress(payload))]

    def aliases(self,lemma,kinds):
        return [r for r in self.db.execute("SELECT identifier,kind,aspect,polarity FROM alias WHERE derived=? ORDER BY identifier,kind,aspect,polarity",(exact(lemma),)) if r[1] in kinds]

    def alias_count(self,identifier,kind,aspect,polarity):
        return self.db.execute("SELECT count(*) FROM alias WHERE identifier=? AND kind=? AND aspect=? AND polarity=?",(identifier,kind,aspect,polarity)).fetchone()[0]


def table_rows(rows):
    """One row per attested form/category/slot; stable pedagogical ordering."""
    output=[]
    for surface,tag,qualifiers in rows:
        model=decode_tag(tag)
        for cell in cells(tag):
            output.append({"form":surface,"table":model["table"],"slot":cell,
                           "sgjp_tag":tag,"sgjp_extra_fields":qualifiers})
    def rank(row):
        d=row["slot"];table=row["table"]
        return (ORDER.index(table) if table in ORDER else len(ORDER),table,
                ["singular","plural"].index(d["number"]) if "number" in d else -1,
                list(PERSONS.values()).index(d["person"]) if "person" in d else -1,
                list(CASES.values()).index(d["case"]) if "case" in d else -1,
                (["masculine","masculine-personal","masculine-animate","masculine-inanimate",
                  "feminine","neuter","virile","nonvirile"].index(d["gender"]) if "gender" in d else -1),
                row["form"],row["sgjp_tag"],tuple(row["sgjp_extra_fields"]))
    return sorted(output,key=rank)


def display_tables(rows):
    """Group spellings in display cells; retain raw evidence for every variant."""
    tables={}
    for row in rows:
        slot=dict(row["slot"])
        if (row["table"] in {"adjective","active-participle","passive-participle"}
                and slot.get("number")=="plural" and "gender" in slot):
            slot["gender"]="virile" if slot["gender"]=="masculine-personal" else "nonvirile"
        table=tables.setdefault(row["table"],{})
        # Dict key preserves the insertion order from the explicitly sorted rows.
        cell=table.setdefault(canonical_json(slot),{"slot":slot,"forms":{}})
        evidence=cell["forms"].setdefault(row["form"],[])
        item={"tag":row["sgjp_tag"],"extra_fields":row["sgjp_extra_fields"]}
        if item not in evidence:evidence.append(item)
    return [{"table":name,"cells":[{"slot":c["slot"],
             "forms":[{"form":f,"evidence":e} for f,e in c["forms"].items()]}
             for c in grouped.values()]} for name,grouped in tables.items()]


def candidates(reference,title,pos):
    """Reference paradigms by exact lemma and POS. Never assert sense equivalence."""
    allowed=TABLE_POS.get(pos,set())
    result=[]
    for identifier in reference.ids(title):
        rows=[r for r in reference.rows(identifier) if r[1].split(":")[0] in allowed]
        if not rows:continue
        kind="adjectival-pronoun-candidate" if pos in {"pron","det"} and all(r[1].split(":")[0]=="adj" for r in rows) else "exact-lemma-pos-candidate"
        result.append({"identifier":identifier,"relation":kind,"rows":table_rows(rows)})
    return result
