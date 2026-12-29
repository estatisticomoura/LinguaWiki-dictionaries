#!/usr/bin/env python3
"""Stage 5: optional SGJP corroboration and reflexive conditional repair.
No AI or external executable required. Strict positional SGJP tag mapping,
no invented spellings. Definitions and previous source lineage are preserved.
"""
import argparse
from collections import Counter,defaultdict
import gzip
import json
from pathlib import Path
import time

from build_dictionary_pack import records,real_senses,file_checksum
from polish_morphology import surfaces
from polish_quality import GENDER,NUMBER,PERSON,tally
from polish_stage4 import assessment,compound_gender,cell_keys,cells
from polish_declension import CASES, parts

SGJP_URL="https://download.sgjp.pl/morfeusz/current/"
CASE=dict(zip("nom gen dat acc inst loc voc".split(),CASES))
NUM={"sg":"singular","pl":"plural"}
PERSON_MAP={"pri":"first-person","sec":"second-person","ter":"third-person"}
GENDER_MAP={"m1":"masculine","m2":"masculine","m3":"masculine","f":"feminine","n":"neuter"}
VERBAL={"fin","praet","cond","bedzie","impt","imps","inf","pact","ppas","ger","pant","pcon","pacta","winien","aglt"}
PRON={"adj","ppron12","ppron3"}
MORPH=set(CASES)|GENDER|NUMBER|{"animate","inanimate"}
FINITE_DIM=GENDER|NUMBER|PERSON|{"past","present","future","conditional","imperative","impersonal"}


def header(path):
    lines=[]
    with gzip.open(path,"rt",encoding="utf8") as f:
        for line in f:
            lines.append(line.rstrip("\n"))
            if line.strip()=="#</COPYRIGHT>":break
            if len(lines)>100:raise ValueError("SGJP copyright header missing")
    if not lines or not lines[0].startswith("#!DICT-ID pl.sgjp.") or lines[-1]!="#</COPYRIGHT>":
        raise ValueError("Unrecognized SGJP data/header")
    return {"dictionary_id":lines[0].split(" ",1)[1],"copyright_notice":"\n".join(lines[1:-1]).removeprefix("#<COPYRIGHT>\n")}


def nominal_analyses(tag):
    fields=tag.split(":")
    if len(fields)<5 or fields[0] not in {"adj","pact","ppas"}:return []
    kind,n,c,g,feature=fields[:5]
    if kind=="adj" and feature!="pos":return []
    if kind in {"pact","ppas"} and (feature not in {"perf","imperf"} or len(fields)!=6 or fields[5] not in {"aff","neg"}):return []
    if any(x not in NUM for x in n.split(".")) or any(x not in CASE for x in c.split(".")) or any(x not in GENDER_MAP for x in g.split(".")):return []
    result=[]
    for number in n.split("."):
        groups=defaultdict(set)
        for gender in g.split("."):
            mapped=GENDER_MAP[gender] if number=="sg" else "virile" if gender=="m1" else "nonvirile"
            if number=="sg" and gender in {"m1","m2","m3"}:groups[mapped].add("inanimate" if gender=="m3" else "animate")
            else:groups[mapped]
        for gender,animacy in groups.items():
            shape={NUM[number],gender}|{CASE[x] for x in c.split(".")}|animacy
            if kind in {"pact","ppas"}:shape|={"participle","active" if kind=="pact" else "passive"}
            result.append(shape)
    return result


def finite_analyses(tag):
    f=tag.split(":");k=f[0]
    if k in {"fin","bedzie","impt"} and len(f)>=3 and f[1] in NUM and f[2] in PERSON_MAP:
        if k=="impt":tense="imperative"
        elif k=="bedzie":tense="future"
        elif len(f)==4 and f[3] in {"perf","imperf"}:tense="future" if f[3]=="perf" else "present"
        else:return []
        return [{tense,NUM[f[1]],PERSON_MAP[f[2]]}]
    if k in {"praet","cond"} and len(f)==5 and f[1] in NUM and f[3] in PERSON_MAP and f[4] in {"perf","imperf"}:
        if any(x not in GENDER_MAP for x in f[2].split(".")):return []
        genders={GENDER_MAP[x] if f[1]=="sg" else "virile" if x=="m1" else "nonvirile" for x in f[2].split(".")}
        return [{("past" if k=="praet" else "conditional"),NUM[f[1]],PERSON_MAP[f[3]],g} for g in genders]
    return []


def compatible_shape(a,b,groups):
    return all(not a&g or not b&g or bool(a&g&b) for g in groups)


def refine_participle(raw, analyses):
    """Keep only exact subtype and non-conflicting explicit dimensions.
    Split syncretic number/gender analyses; never multiply cases across them."""
    t=set(raw); result=[]
    if "participle" not in t or "adverbial" in t or len(t&{"active","passive"})!=1:return result
    for shape in analyses:
        if t&{"active","passive"}!=shape&{"active","passive"}:continue
        if not compatible_shape(t,shape,[NUMBER,GENDER,set(CASES),{"animate","inanimate"}]):continue
        # Narrow case alternatives if an existing case was explicit.
        if t&set(CASES):shape=(shape-set(CASES))|(shape&t&set(CASES))
        if t&{"animate","inanimate"}:shape=(shape-{"animate","inanimate"})|(shape&t&{"animate","inanimate"})
        new=(t-MORPH)|shape
        if new not in result:result.append(new)
    return result


def refine_finite(raw, analyses):
    t=set(raw)
    if not t&{"past","present","future","conditional","imperative"}:return None
    compatible=[]
    for shape in analyses:
        if not compatible_shape(t,shape,[NUMBER,GENDER,PERSON,{"past","present","future","conditional","imperative"}]):continue
        if not t&shape&{"past","present","future","conditional","imperative"}:continue
        if len(t&NUMBER)>1 or len(t&GENDER)>1 or len(t&PERSON)>1:continue
        new=t|shape
        if new not in compatible:compatible.append(new)
    return compatible[0] if len(compatible)==1 else None


def reflexive_gender(surface,t):
    words=surface.split()
    if len(words)==3 and words[1] in {"się","sobie"}:
        return compound_gender(words[0]+" "+words[2],t)
    return None


def pronoun_rows(lemma,refs,english):
    """Exact same lemma + unique matching SGJP adjectival lexeme; EN
    corroborates >=6 distinct cells and >=3 spellings. Require each SGJP
    surface to be independently attested in EN or equal to the headword.
    No EN malformed spelling or SGJP tag is silently reinterpreted."""
    ref_forms=[]
    support=defaultdict(set)
    spelling=set()
    for f in english:
        if any(ch.isdigit() for ch in f.get("form","")):continue
        for surface in parts(f.get("form")):
            spelling.add(surface)
            for key in cell_keys("pron",f):support[key].add(surface)
    for surface,tag,qual in refs:
        if qual and qual not in {"pot."}:continue
        for tags in nominal_analyses(tag):
            if surface not in spelling and surface!=lemma:continue
            if qual=="pot.":tags.add("colloquial")
            # Preserve source qualifiers on the same spelling where attested.
            # If any EN variant bears archaic/literary qualifiers keep them.
            for f in english:
                if f.get("form")==surface:
                    tags|=set(f.get("tags") or [])&{"archaic","literary","obsolete","colloquial","rare"}
            ref_forms.append({"form":surface,"tags":sorted(tags)})
    overlap=set();overlap_surfaces=set()
    for f in ref_forms:
        for key in cell_keys("pron",f):
            # English often has unmarked plural gender for syncretic slots.
            if f["form"] in support.get(key,set())|support.get((key[0],key[1],"-"),set()):
                overlap.add(key);overlap_surfaces.add(f["form"])
    if len(overlap)<6 or len(overlap_surfaces)<3:return [],len(overlap)
    return list({json.dumps(f,sort_keys=True,ensure_ascii=False):f for f in ref_forms}.values()),len(overlap)


def run(primary,prior,sgjp,english,output,audit,report):
    start=time.monotonic()
    previous=json.loads(prior.read_text())
    if previous.get("prototype")!=3 or previous.get("release_ready") is not False or file_checksum(primary)!=previous.get("output_sha256"):raise ValueError("Stage 4 hash mismatch")
    cache=json.loads(Path(str(english)+".json").read_text())
    if cache.get("source_sha256")!=previous["secondary"]["sha256"] or cache.get("cache_sha256")!=file_checksum(english):raise ValueError("English cache lineage mismatch")
    if any(p.exists() for p in (output,audit,report)):raise FileExistsError("Use fresh outputs")
    if len({p.resolve() for p in (primary,prior,sgjp,english,output,audit,report)})!=7:raise ValueError("Paths must differ")
    source=header(sgjp);source.update({"url":SGJP_URL,"sha256":file_checksum(sgjp),"license":"BSD-2-Clause","license_url":"https://morfeusz.sgjp.pl/doc/license/en"})
    targets=defaultdict(set);primary_pron=Counter()
    for r in records(primary,"pl"):
        pos,lemma=r.get("pos"),r["word"]
        if not real_senses(r):continue
        if pos in {"pron","det"}:primary_pron[lemma]+=1
        if pos=="verb":
            for f in r.get("forms") or []:
                t=set(f.get("tags") or [])
                if not surfaces(f.get("form")):continue
                if "participle" in t and "adverbial" not in t or assessment(f["form"],t)["missing"]:
                    targets[lemma].update(surfaces(f["form"]))
    eng=defaultdict(list)
    for r in records(english,"pl"):
        if r.get("pos") in {"pron","det"} and r.get("word") in primary_pron and real_senses(r) and r.get("forms"):
            eng[r["word"]].append(r["forms"])
    ids=defaultdict(set);pron_ids=defaultdict(set);vrefs=defaultdict(list);prefs=defaultdict(list);stats=Counter()
    with gzip.open(sgjp,"rt",encoding="utf8") as f:
        for line in f:
            fields=line.rstrip("\n").split("\t")
            if len(fields)<3:continue
            surface,identifier,tag=fields[:3];lemma=identifier.split(":",1)[0];kind=tag.split(":",1)[0]
            qual=fields[4] if len(fields)>4 else ""
            stats["sgjp_rows_scanned"]+=1
            if lemma in targets and kind in VERBAL:
                ids[lemma].add(identifier)
                if surface in targets[lemma] and not qual:vrefs[(lemma,surface)].append(tag)
            if lemma in primary_pron and kind in PRON:
                pron_ids[lemma].add(identifier)
                if kind=="adj":prefs[lemma].append((surface,tag,qual))
    before=Counter();after=Counter()
    def emit(f,x):f.write(json.dumps(x,ensure_ascii=False,separators=(",",":"))+"\n")
    with gzip.open(output,"wt",encoding="utf8",compresslevel=3) as out,gzip.open(audit,"wt",encoding="utf8",compresslevel=3) as log:
        for index,r in enumerate(records(primary,"pl"),1):
            pos,lemma=r.get("pos"),r["word"];stats["records"]+=1
            if pos=="verb" and real_senses(r):
                result=[]
                for i,f in enumerate(r.get("forms") or []):
                    raw=f.get("tags") or [];surface=f.get("form","")
                    if not surfaces(surface) or set(raw)&{"table-tags","inflection-template"}:
                        result.append(f);continue
                    t=set(raw); a=assessment(surface,t);tally(before,a)
                    new=[];origin=None
                    if not t&GENDER:
                        g=reflexive_gender(surface,t)
                        if g:new=[t|{g}];origin="rule:pl_medial_reflexive_conditional_v1";stats["medial_conditional_rows"]+=1
                    if not new and len(ids.get(lemma,()))==1:
                        tags=vrefs.get((lemma,surface),[])
                        if "participle" in t and "adverbial" not in t:
                            new=refine_participle(raw,[shape for tag in tags for shape in nominal_analyses(tag)])
                            if new and all("case" not in assessment(surface,x)["missing"] for x in new) and "case" in a["missing"]:
                                stats["participle_input_rows_case_resolved"]+=1
                            if new:origin="sgjp:exact_lexeme_surface_participle"
                        elif a["missing"]:
                            candidate=refine_finite(raw,[shape for tag in tags for shape in finite_analyses(tag)])
                            if candidate and candidate!=t:new=[candidate];origin="sgjp:exact_lexeme_surface_finite";stats["sgjp_finite_rows"]+=1
                    if not new:new=[t]
                    # An existing complete finite analysis must not be replaced.
                    changed=any(x!=t for x in new) or len(new)>1
                    if changed:
                        stats["verb_input_rows_changed"]+=1
                        if len(new)>1:stats["split_rows_added"]+=len(new)-1
                        emit(log,{"lemma":lemma,"surface":surface,"location":f"{index}:forms:{i}","before":raw,"after":[sorted(x) for x in new],"source":origin,"sgjp_tags":vrefs.get((lemma,surface),[]) if origin and origin.startswith("sgjp:") else []})
                    for shape in new:
                        tally(after,assessment(surface,shape))
                        result.append(dict(f,tags=[x for x in raw if x in shape]+sorted(shape-t)) if changed else f)
                if "forms" in r:r["forms"]=result
            elif pos in {"pron","det"} and real_senses(r) and not cells(pos,r.get("forms") or []):
                if primary_pron[lemma]==1 and len(eng[lemma])==1 and len(pron_ids.get(lemma,()))==1:
                    additions,overlap=pronoun_rows(lemma,prefs.get(lemma,[]),eng[lemma][0])
                    if additions:
                        r["forms"]=(r.get("forms") or [])+additions
                        stats["pronoun_lemmas_enriched"]+=1;stats["pronoun_rows_added"]+=len(additions)
                        for f in additions:emit(log,{"pos":pos,"lemma":lemma,"surface":f["form"],"after":f["tags"],"source":"sgjp:unique_lexeme_english_corroborated","overlap_cells":overlap})
            emit(out,r)
    result={"prototype":4,"scope":"Stage 5 experimental SGJP corroboration; existing primary headwords",
            "primary":previous["primary"],"secondary":previous["secondary"],"sgjp":source,
            "previous_output_sha256":previous["output_sha256"],"previous_report_sha256":file_checksum(prior),
            "output_sha256":file_checksum(output),"audit_sha256":file_checksum(audit),"release_ready":False,
            "counts":dict(stats),"quality_v4":{"verb_table_before":dict(before),"verb_table_after":dict(after)},"elapsed_seconds":round(time.monotonic()-start,2)}
    report.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    return result


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for key in ("primary","prior","sgjp","english","output","audit","report"):p.add_argument("--"+key,type=Path,required=True)
    print(json.dumps(run(**vars(p.parse_args())),ensure_ascii=False,indent=2))
