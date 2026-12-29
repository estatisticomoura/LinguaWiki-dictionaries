"""Supplement old SGJP audit without re-running XML extraction or changing senses."""
from collections import Counter, defaultdict
from functools import lru_cache
import gzip
import hashlib
import json
from pathlib import Path
from polish_reference_paradigms import (cells, decode_tag, exact, table_rows, candidates, display_tables,
                                         canonical_json, Reference)
from polish_progress import track
from polish_headword_forms import DIMENSIONS
from polish_form_reference_audit import GRAMMAR, explicit_verb

# Participle mismatch is a different reference identity, not evidence of
# malformed Polish. Keep original outcomes beside supplementary evidence.
TARGET_KINDS={"participle form","pronoun form","numeral form","determiner form"}
SUPPORTED={"participle form":{"pact","ppas"},"pronoun form":{"ppron12","ppron3","siebie","adj"},
           "determiner form":{"adj"},"numeral form":{"num"},
           "verb form":{"fin","bedzie","impt","praet","cond","winien","imps"}}
CONFIRMED={"dimensions_corroborated","constraints_corroborated"}


@lru_cache(maxsize=2048)
def grammar_shapes(tag):
    model=decode_tag(tag);table=model["table"];kind=model["kind"]
    result=[]
    if table in {"past-stem","modal-stem"}:return []
    for row in cells(tag):
        shape=set()
        for dim in ("number","case","person","degree"):
            if dim in row:shape.add(row[dim])
        gender=row.get("gender")
        if gender and gender.startswith("masculine-"):
            if row.get("number")=="plural":
                shape.add("virile" if gender=="masculine-personal" else "nonvirile")
            else:
                shape.add("masculine")
                shape.add("inanimate" if gender=="masculine-inanimate" else "animate")
                shape.add("personal" if gender=="masculine-personal" else "nonpersonal")
        elif gender:
            shape.add("nonvirile" if row.get("number")=="plural" and gender in {"feminine","neuter"} else gender)
        if table in {"present","future","past","conditional","imperative"}:
            shape.add(table)
            if table in {"present","future","past"}:shape.add("indicative")
        if table=="nonpast":shape.update(("present","future","indicative"))
        if table=="modal-present":shape.update(("present","indicative"))
        if table=="impersonal-past":shape.update(("past","impersonal"))
        if kind in {"pact","ppas"}:shape.update(("participle","active" if kind=="pact" else "passive"))
        if kind=="depr":shape.add("deprecative")
        if shape not in result:result.append(shape)
    return result


def matches_source(analysis,shapes):
    explicit=set(analysis["tags"])&GRAMMAR
    missing=analysis.get("missing_dimensions") or []
    alternatives=analysis.get("alternative_dimensions") or {}
    na=analysis.get("not_applicable_dimensions") or []
    result=[]
    for shape in shapes:
        if not explicit or not explicit<=shape:continue
        if any(not shape&DIMENSIONS[d] for d in missing):continue
        if any(not shape&set(options) for options_d,options in alternatives.items()):continue
        if any(shape&DIMENSIONS[d] for d in na):continue
        result.append(shape)
    return result


class Reaudit:
    def __init__(self,reference):
        self.reference=reference
        self.direct=lru_cache(maxsize=8192)(reference.ids)
        self.aliases=lru_cache(maxsize=8192)(lambda title:reference.aliases(title,{"pact","ppas"}))
        self.alias_count=lru_cache(maxsize=8192)(reference.alias_count)

    def outcome(self,analysis):
        kind=analysis["form_kind"];title=exact(analysis["target"]);surface=exact(analysis["surface"])
        if title.startswith("-") or surface.startswith("-") or analysis.get("source_pos")=="suffix":
            return {"status":"bound_form_out_of_scope","evidence":[]}
        kinds=SUPPORTED.get(kind,set())
        edges=[(identifier,None,None,None) for identifier in self.direct(title)]
        if kind=="participle form":edges.extend(self.aliases(title))
        evidence=[];seen=False;matched_surface=False
        for identifier,derived,aspect,polarity in edges:
            for word,tag,extras in self.reference.rows(identifier):
                if tag.split(":")[0] not in kinds:continue
                model=decode_tag(tag)
                raw=model["raw_dimensions"]
                if derived and (model["kind"]!=derived or ".".join(raw.get("aspect",[]))!=aspect
                                or raw.get("polarity")!=[polarity]):continue
                seen=True
                if exact(word)!=surface:continue
                matched_surface=True
                matched=matches_source(analysis,grammar_shapes(tag))
                if not matched:continue
                relation=("derived-participle" if derived else "adjectival-pronoun-candidate" if
                          kind in {"pronoun form","determiner form"} and model["kind"]=="adj" else "exact-lemma")
                item={"identifier":identifier,"tag":tag,"extra_fields":extras,"reference_relation":relation,
                      "compatible_shapes":[sorted(s) for s in matched]}
                if derived:
                    item.update({"derived_lemma":title,"canonical_variants":self.alias_count(identifier,derived,aspect,polarity)})
                if item not in evidence:evidence.append(item)
        if not evidence:
            return {"status":("no_compatible_dimensions" if matched_surface else "no_matching_surface" if seen else
                              "no_reference_lemma_or_pos"),"evidence":[]}
        # A spelling compatible with two lexeme IDs or two canonical aliases
        # remains a candidate. Never assign a semantic identity on this basis.
        ids={q["identifier"] for q in evidence}
        subtypes={(q["identifier"],q["tag"].split(":")[0],
                   tuple(decode_tag(q["tag"])["raw_dimensions"].get("aspect",[])),
                   decode_tag(q["tag"])["raw_dimensions"].get("polarity",[""])[0])
                  for q in evidence if q["reference_relation"]=="derived-participle"}
        ambiguous=(len(ids)>1 or len(subtypes)>1 or any(q.get("canonical_variants",1)>1 for q in evidence))
        alts=analysis.get("alternative_dimensions") or {}
        covered=set().union(*(set(s) for q in evidence for s in q["compatible_shapes"]))
        missing_alts={key:sorted(set(vals)-covered) for key,vals in alts.items() if set(vals)-covered}
        status=("multiple_reference_candidates" if ambiguous else "alternatives_partly_supported" if missing_alts else
                "constraints_corroborated" if alts or analysis.get("missing_dimensions") else "dimensions_corroborated")
        return {"status":status,"reference_ids":sorted(ids),"evidence":evidence,
                "uncovered_alternatives":missing_alts,"source_tags_unchanged":True}


def audit(reference,prior,output,expected_sha,expected_count=None):
    """Reaudit only targeted categories from the existing reference JSONL."""
    scanner=Reaudit(reference);counts=defaultdict(Counter);transitions=defaultdict(Counter)
    samples=defaultdict(list);relations=Counter();hashed=hashlib.sha256();total=0;seen=0
    with prior.open("rb") as source, gzip.open(output,"wt",encoding="utf-8",compresslevel=3) as out:
        for line in track(source,"Reauditoria morfológica",expected_count,"análises"):
            hashed.update(line)
            old=json.loads(line);seen+=1
            a=old["analysis"];kind=a["form_kind"]
            if kind not in TARGET_KINDS and not (kind=="verb form" and old["status"]=="unmodeled_reference_tag"):continue
            outcome=scanner.outcome(a);total+=1
            status=outcome["status"];counts[kind][status]+=1
            transitions[kind][old["status"]+" -> "+status]+=1
            relations.update({e["reference_relation"] for e in outcome["evidence"]})
            item={"record_order":old["record_order"],"analysis":a,"previous_status":old["status"],**outcome}
            out.write(canonical_json(item)+"\n")
            key=kind+" / "+status
            if len(samples[key])<4:samples[key].append(item)
    if hashed.hexdigest()!=expected_sha:raise ValueError("Previous reference audit hash mismatch")
    if expected_count is not None:
        if seen!=expected_count:raise ValueError("Prior analysis count mismatch")
    return {"schema":"linguawiki.polish-supplementary-reference-audit.v1","prior_sha256":expected_sha,
            "original_analyses_scanned":seen,"selected_analyses":total,"by_kind":dict(counts),
            "transitions":dict(transitions),"evidence_relations":dict(relations),"samples":dict(samples),
            "scope":"supplementary evidence only; exact canonical SGJP aliases, not semantic identity",
            "release_ready":False}


def previews(reference,source_samples):
    """Expose reference tables alongside original records, not merged senses."""
    result={}
    for title,sample in source_samples["titles"].items():
        entries=[]
        for item in sample["records"]:
            record=item["source"]
            pos=item["pos"]
            if not record.get("forms") or pos not in {"verb","noun","name","proper-noun","adj","pron","det","num","adv"}:
                # Explicit verbal nouns may have only one source link.
                if pos!="noun" or not explicit_verb(record):continue
            direct=candidates(reference,title,pos)
            if pos=="noun":
                verb=explicit_verb(record)
                if verb:
                    for identifier,kind,aspect,polarity in reference.aliases(title,{"ger"}):
                        if identifier.split(":",1)[0]!=verb:continue
                        if reference.alias_count(identifier,kind,aspect,polarity)!=1:continue
                        rows=[r for r in reference.rows(identifier) if r[1].split(":")[0]==kind
                              and decode_tag(r[1])["raw_dimensions"].get("polarity")==[polarity]
                              and ".".join(decode_tag(r[1])["raw_dimensions"].get("aspect",[]))==aspect]
                        direct.append({"identifier":identifier,"relation":"explicit-verbal-noun-paradigm-candidate",
                                       "rows":table_rows(rows)})
            if direct:
                for candidate in direct:
                    candidate["tables"]=display_tables(candidate.pop("rows"))
                entries.append({"edition":item["edition"],"ordinal":item["ordinal"],"pos":pos,
                                "source_forms":record.get("forms",[]),"reference_candidates":direct})
        result[title]=entries
    return {"scope":"selected reference tables; unmerged source records; not a production pack","titles":result}
