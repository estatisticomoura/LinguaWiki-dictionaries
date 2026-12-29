"""Read-only interpretation of Polish entries for the hybrid QA reader."""
import re
from functools import lru_cache

from build_dictionary_pack import is_form_sense, pronunciations, sense_definition
from build_hybrid_staging import decode, exact
from polish_entry_routes import recover_clauses, sense_targets
from polish_headword_forms import KINDS, parse_template

# Narrow standalone form references seen in Polish noun/pronoun senses.
REFERENCE = re.compile(r"(?:(?:lp|lm|mos|nmos) )*od: ([^\W\d_]+(?:, [^\W\d_]+)*)(?: \([^()]*\))?")


def interpret(record, edition, evidence=()):
    """Return a derived view, preserving source records and parallel homographs."""
    targets={exact(t) for t in evidence if t}
    definitions=[]
    definition_indices=[]
    examples=[]
    corrections=[]
    analyses=[]
    if edition=="en":
        templates=[t for t in record.get("head_templates") or [] if t.get("name")=="pl-head"
                   and (t.get("args") or {}).get("1") in KINDS]
        if len(templates)==1:
            try:
                analyses=parse_template(exact(record["word"]),record.get("pos"),templates[0],evidence_mode=True)
            except ValueError:
                analyses=recover_clauses(exact(record["word"]),record.get("pos"),templates[0])
                if analyses:corrections.append("explicit_independent_clauses")
            targets.update(a["target"] for a in analyses)
    for i,sense in enumerate(record.get("senses") or []):
        gloss=sense_definition(sense)
        targets.update(exact(t) for t in sense_targets(edition,sense,gloss))
        if not gloss:
            continue
        if analyses and " ― " in gloss and len(sense["glosses"])==1:
            text,translation=gloss.split(" ― ",1)
            if text.strip() and translation.strip() and re.search(r"(?<!\w)"+re.escape(record["word"])+r"(?!\w)",text,re.I):
                examples.append({"text":text,"translation":translation})
                corrections.append("translated_example")
                continue
        if edition=="pl" and record.get("pos") in {"pron","noun","adj","num"}:
            reference=REFERENCE.fullmatch(gloss)
            if reference:
                targets.update(exact(t) for t in reference[1].split(", "))
                corrections.append("explicit_polish_reference")
                continue
        if not is_form_sense(sense) and "form-of" not in (record.get("tags") or ()):
            definitions.append(gloss)
            definition_indices.append(i)
    return {"pos":record.get("pos"),"definition_indices":definition_indices,"definitions":definitions,"targets":sorted(targets),
            "corrected":corrections,"examples":examples,"analyses":analyses,
            "pronunciations":pronunciations(record)}


def reader(db):
    @lru_cache(maxsize=512)
    def lookup(title):
        result=[]
        for rid,ed,blob in db.execute("""SELECT r.id,r.edition,r.payload FROM title t
             JOIN record r ON r.title_id=t.id WHERE t.exact_key=? ORDER BY r.edition,r.ordinal""",(exact(title),)):
            record=decode(blob)
            if exact(record.get("word",""))!=exact(title) or record.get("lang_code")!="pl" or ed not in ("pl","en"):
                raise ValueError(f"Invalid entry identity {rid}")
            evidence=[target for target, in db.execute("SELECT target FROM form_evidence WHERE record_id=?",(rid,))]
            result.append({"id":rid,"edition":ed,**interpret(record,ed,evidence)})
        return result
    return lookup


def reverse_candidates(db,queries):
    """One batch pass to diagnose missing routes. Never alter the lookup index."""
    from polish_progress import track
    from polish_reference_paradigms import CASES, PERSONS
    from collections import defaultdict
    result=defaultdict(list)
    if not queries:return {}
    n=db.execute("SELECT count(*) FROM record WHERE lexical_senses>0").fetchone()[0]
    rows=db.execute("""SELECT r.id,t.exact_key,r.edition,r.payload FROM record r
                       JOIN title t ON t.id=r.title_id WHERE r.lexical_senses>0 ORDER BY r.id""")
    inflection=set(CASES.values()) | set(PERSONS.values()) | {"past","present","future","imperative","conditional"}
    for rid,lemma,ed,blob in track(rows,"Conferência das flexões",n,"registros"):
        record=decode(blob)
        for f in record.get("forms") or []:
            surface=exact(f.get("form") or "")
            if surface not in queries or surface==lemma:continue
            tags=set(f.get("tags") or ())
            if not tags & inflection or tags & {"error-unrecognized-form","inflection-template","table-tags"}:
                continue
            if not interpret(record,ed)["definitions"]:continue
            evidence={"lemma":lemma,"edition":ed,"record_id":rid,"tags":sorted(tags)}
            if evidence not in result[surface]:result[surface].append(evidence)
    return dict(result)
