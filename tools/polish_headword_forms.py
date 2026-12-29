#!/usr/bin/env python3
"""Recover explicitly rendered Polish pl-head form-of analyses.

The English Wiktionary sometimes encodes the form-of gloss inside the
headword template rather than a normal definition list. Upstream may
return a no-gloss sense but preserve the template expansion. Interpret
only a narrow, explicit grammar vocabulary and exact lemma from pl-head.
Never infer from the spelling or combine source homographs. Experimental
sidecar only: no change to the original source or current package schema.
"""
from polish_progress import track
import argparse
from collections import Counter
import itertools
import json
from pathlib import Path
import re
import unicodedata

from build_dictionary_pack import records, sense_definition
from polish_direct_sample import digest
from polish_declension import CASES, NUMBERS, GENDERS
from polish_quality import PERSON, TENSE, MOOD

KINDS = {"noun form":{"noun"}, "proper noun form":{"name","proper-noun"},
         "adjective form":{"adj"}, "verb form":{"verb"},
         "participle form":{"verb","adj"}, "pronoun form":{"pron"},
         "determiner form":{"det"}, "numeral form":{"num"}}
DIMENSIONS = {
    "case":set(CASES), "number":set(NUMBERS), "gender":set(GENDERS),
    "person":set(PERSON), "tense":set(TENSE), "mood":set(MOOD),
    "animacy":{"animate","inanimate","personal","nonpersonal"},
    "degree":{"positive","comparative","superlative"},
    "impersonality":{"impersonal"},
}
QUALIFIERS = {"deprecative","archaic","obsolete","rare","colloquial","dated","formal","literary"}
TAG_DIM = {tag:dim for dim, tags in DIMENSIONS.items() for tag in tags}


def exact(value):
    return unicodedata.normalize("NFC",str(value or ""))


def parse_template(title, pos, template, *, evidence_mode=False):
    if template.get("name")!="pl-head":
        raise ValueError("not pl-head")
    args=template.get("args") or {}
    kind=args.get("1")
    if kind not in KINDS:
        raise ValueError("unsupported or mismatched form kind")
    # Keep explicit source sense IDs, never assume they equal a sense in
    # another edition. Reject unrecognized inline modifiers.
    target=re.fullmatch(r"([^<>\n]+?)(?:<id:([^<>\n]+)>)?",str(args.get("2") or ""))
    if not target:
        raise ValueError("unsupported or absent target")
    lemma=exact(target.group(1).strip())
    source_id=target.group(2)
    if not lemma:
        raise ValueError("empty target")
    # English Wiktionary can use Polish suffix entries with a noun/verb/
    # adjective form template. Only accept explicit bound forms on both sides;
    # retain suffix POS rather than reclassifying them as free words.
    suffix_form = (pos == "suffix" and title.startswith("-") and
                   lemma.startswith("-") and len(title)>1 and len(lemma)>1 and
                   kind in {"noun form","verb form","adjective form"})
    if pos not in KINDS[kind] and not suffix_form:
        raise ValueError("unsupported or mismatched form kind")
    lines=[l.strip() for l in str(template.get("expansion") or "").splitlines() if l.strip()]
    if len(lines)<2 or not (lines[0]==title or lines[0].startswith(title+" ")):
        raise ValueError("headword mismatch or missing expansion")
    recovered=[]
    items=[]
    # The same template can either emit one definition per line or an
    # "inflection of L:" header followed by explicit nested inflection rows.
    # Validate the target once, then parse each child independently.
    target_label=re.escape(lemma)+r'(?: \([“"][^\n]*[”"]\))?'
    if evidence_mode:
        # A rendered template may mix a nested list and flat definitions.
        # Store each verbatim clause with its explicit target context.
        parent=None; children=0
        for line in lines[1:]:
            if re.fullmatch(r"#\s+inflection of "+target_label+r":",line):
                if parent is not None and not children:raise ValueError("empty nested inflection list")
                parent=line;children=0;continue
            child=re.fullmatch(r"##\s+(.+)",line)
            if child:
                if parent is None:raise ValueError("unexpected nested inflection line")
                items.append((child.group(1),parent+"\n"+line));children+=1;continue
            if parent is not None and not children:raise ValueError("empty nested inflection list")
            parent=None
            match=re.fullmatch(r"#\s+(.+?) of "+target_label,line)
            if not match:raise ValueError("ambiguous or unsupported expansion line")
            items.append((match.group(1),line))
        if parent is not None and not children:raise ValueError("empty nested inflection list")
    elif re.fullmatch(r"#\s+inflection of "+target_label+r":",lines[1]):
        for line in lines[2:]:
            child=re.fullmatch(r"##\s+(.+)",line)
            if not child:
                raise ValueError("unexpected nested inflection line")
            items.append((child.group(1),lines[1]+"\n"+line))
        if not items:
            raise ValueError("empty nested inflection list")
    else:
        for line in lines[1:]:
            match=re.fullmatch(r"#\s+(.+?) of "+target_label,line)
            if not match:
                raise ValueError("ambiguous or unsupported expansion line")
            items.append((match.group(1),line))
    for description,source_definition in items:
        dimensions={}
        qualifiers=set()
        # Parenthesized usage qualifiers are explicit, not lexical grammar.
        q=re.match(r"^\(([^()]+)\)\s+",description)
        if q:
            if q.group(1) not in QUALIFIERS:
                raise ValueError("unknown qualifier")
            qualifiers.add(q.group(1));description=description[q.end():]
        for token in description.split():
            if token in QUALIFIERS:
                qualifiers.add(token);continue
            values=token.split("/")
            dims={TAG_DIM.get(v) for v in values}
            if len(dims)!=1 or None in dims:
                raise ValueError("unknown or mixed grammatical labels")
            dim=next(iter(dims))
            if dim in dimensions:
                raise ValueError("duplicate grammatical dimension")
            dimensions[dim]=values
        missing=[]
        not_applicable=[]
        impersonal="impersonal" in dimensions.get("impersonality",[])
        if impersonal:
            # Only explicitly attested impersonal past. No fabricated agreement.
            if not evidence_mode or kind!="verb form" or dimensions.get("tense")!=["past"] or set(dimensions)!={"impersonality","tense"}:
                raise ValueError("unsupported impersonal description")
            not_applicable=["person","number","gender"]
        elif kind=="verb form":
            required={"person","number"}
            if not required <= dimensions.keys() or not ({"tense","mood"} & dimensions.keys()):
                raise ValueError("incomplete finite description")
            if (any(x in dimensions.get("tense",[]) for x in ("past","pluperfect"))
                or "conditional" in dimensions.get("mood",[])) and "gender" not in dimensions:
                if not evidence_mode:raise ValueError("missing required agreement gender")
                missing.append("gender")
            if "case" in dimensions:
                raise ValueError("finite form has nominal case")
        else:
            if not {"case","number"}<=dimensions.keys():
                raise ValueError("incomplete nominal description")
            if kind in {"adjective form","participle form"} and "gender" not in dimensions:
                if not evidence_mode:raise ValueError("missing adjective/participle gender")
                missing.append("gender")
            if {"person","tense","mood","impersonality"} & dimensions.keys():
                raise ValueError("nominal form has finite dimensions")
        # Multiple alternative axes are constraints, never a Cartesian product.
        alternatives={k:sorted(set(v)) for k,v in dimensions.items() if len(v)>1}
        if len(alternatives)>1:
            if not evidence_mode:raise ValueError("multiple alternative dimensions require review")
            options=[[v[0]] for v in dimensions.values() if len(v)==1]
        else:
            options=list(dimensions.values())
            alternatives={}
        for combo in itertools.product(*options):
            shape=set(combo)
            if ("singular" in shape and shape&{"virile","nonvirile"} or
                "plural" in shape and shape&{"masculine","feminine","neuter"}):
                raise ValueError("incompatible agreement gender and number")
            tags=shape|qualifiers|({"participle"} if kind=="participle form" else set())
            recovered.append({"surface":title,"target":lemma,"source_sense_id":source_id,
                "form_kind":kind,"source_pos":pos,"tags":sorted(tags),"source_definition":source_definition,
                "lexical_gender_code":args.get("g"),"source_template":"pl-head",
                "edition":"en","definition_language":"en"})
            if evidence_mode:
                recovered[-1].update({"missing_dimensions":missing,"not_applicable_dimensions":not_applicable,
                    "alternative_dimensions":alternatives,
                    "source_classification":"constrained" if alternatives else "partial" if missing else "explicit"})
    return recovered


def recover_record(row, *, evidence_mode=False):
    """Return (status, independent analyses); never replace extracted senses."""
    if row.get("lang_code")!="pl":
        return "not_polish",[]
    senses=row.get("senses") or []
    if any(sense_definition(s) or s.get("form_of") for s in senses):
        return "existing_gloss_or_form_link",[]
    templates=[t for t in row.get("head_templates") or [] if t.get("name")=="pl-head"
               and (t.get("args") or {}).get("1") in KINDS]
    if not templates:
        return "no_supported_template",[]
    if len(senses)!=1 or "no-gloss" not in (senses[0].get("tags") or []) or len(templates)!=1:
        return "ambiguous_record",[]
    try:
        analyses=parse_template(exact(row["word"]),row.get("pos"),templates[0],evidence_mode=evidence_mode)
        return ("recovered_with_constraints" if evidence_mode and any(a["source_classification"]!="explicit" for a in analyses) else "recovered"),analyses
    except ValueError as err:
        return "unresolved:"+str(err),[]


def audit(source, output, report, *, evidence_mode=False, record_count=None):
    if any(p.exists() for p in (output,report)):
        raise FileExistsError("Use fresh output paths")
    counts=Counter()
    recovered_titles=set()
    classifications=Counter()
    total=0
    with output.open("x",encoding="utf-8") as out:
        for ordinal,row in enumerate(track(records(source,"pl"),"Análise de formas",record_count)):
            status, analyses=recover_record(row,evidence_mode=evidence_mode)
            counts[status]+=1
            if analyses:
                recovered_titles.add(row["word"])
                total+=len(analyses)
                classifications.update(a.get("source_classification","explicit") for a in analyses)
                out.write(json.dumps({"record_order":ordinal,"word":row["word"],
                    "pos":row.get("pos"),"analyses":analyses},ensure_ascii=False)+"\n")
    value={"schema":"linguawiki.polish-pl-head-sidecar.v1","source_sha256":digest(source),
           "output_sha256":digest(output),"counts":dict(counts),
           "recovered_titles":len(recovered_titles),"analyses":total,
           "release_ready":False}
    if evidence_mode:value.update({"schema":"linguawiki.polish-pl-head-sidecar.v2","classifications":dict(classifications),"evidence_mode":True})
    report.write_text(json.dumps(value,ensure_ascii=False,indent=2)+"\n")
    return value


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for arg in ("source","output","report"): p.add_argument(arg,type=Path)
    p.add_argument("--evidence-mode",action="store_true",help="Retain explicit partial/alternative source constraints without guessing tags")
    a=p.parse_args()
    print(json.dumps(audit(a.source,a.output,a.report,evidence_mode=a.evidence_mode),ensure_ascii=False,indent=2))
