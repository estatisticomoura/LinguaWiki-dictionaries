"""Versioned, deterministic Polish morphology evaluation (no model dependency).

Rows, grammatical dimensions, and paradigm coverage are different metrics.
A suffix rule is a linguistic inference, never external attestation.
"""
from collections import Counter
import re

PERSON = {"first-person", "second-person", "third-person"}
NUMBER = {"singular", "plural"}
GENDER = {"masculine", "feminine", "neuter", "virile", "nonvirile"}
NONFINITE = {"infinitive", "participle", "gerund", "noun-from-verb"}
TENSE = {"present", "past", "future", "pluperfect"}
MOOD = {"indicative", "conditional", "imperative", "subjunctive"}


def agreement_gender(surface, tags):
    """Recognize Polish l-participle agreement in explicitly categorized forms.
    Never identify the tense/person by suffix. No rule for unspecified number.
    The periphrastic future can instead contain an infinitive (no agreement).
    """
    t = set(tags)
    if t & NONFINITE or "impersonal" in t or len(t & PERSON) != 1 or len(t & NUMBER) != 1:
        return None
    words = surface.split()
    if words and words[-1] == "się":
        words.pop()
    if not words:
        return None
    w = words[-1]
    p = next(iter(t & PERSON))
    if "pluperfect" in t:
        return {"był":"masculine", "była":"feminine", "było":"neuter",
                "byli":"virile", "były":"nonvirile"}.get(w)
    if "future" in t:
        if len(words) < 2 or words[0] not in {"będę","będziesz","będzie","będziemy","będziecie","będą"}:
            return None
        ending = ""
    elif "conditional" in t:
        ending = {"first-person":"bym" if "singular" in t else "byśmy",
                  "second-person":"byś" if "singular" in t else "byście",
                  "third-person":"by"}[p]
    elif "past" in t:
        ending = {"first-person":"m" if "singular" in t else "śmy",
                  "second-person":"ś" if "singular" in t else "ście",
                  "third-person":""}[p]
        # Masculine singular 1st/2nd person uses -łem/-łeś.
        if "singular" in t and p != "third-person" and w.endswith("łe"+ending):
            return "masculine"
    else:
        return None
    if ending:
        if not w.endswith(ending):
            return None
        w = w[:-len(ending)]
    suffixes = ({"ł":"masculine","ła":"feminine","ło":"neuter"} if "singular" in t
                else {"li":"virile","ły":"nonvirile"})
    # Require a stem before the marker.
    return next((g for s,g in suffixes.items() if len(w)>len(s) and w.endswith(s)), None)


def verb_assessment(surface, tags):
    t = set(tags)
    if t & NONFINITE:
        # Nonfinite subtype/case/voice audit is not yet modeled.
        return {"category":"nonfinite_unmodeled", "missing":[], "conflicts":[], "not_applicable":["finite_person"]}
    missing, conflicts, na = [], [], []
    if not t & (TENSE | MOOD | {"impersonal"}):
        return {"category":"uncategorized", "missing":["finite_category"], "conflicts":[], "not_applicable":[]}
    for name, values in (("tense",TENSE),("mood",MOOD),("person",PERSON),("number",NUMBER),("gender",GENDER)):
        if len(t & values)>1:
            conflicts.append(name)
    if "impersonal" in t:
        na += ["person","number","gender"]
        if t & PERSON:
            conflicts.append("impersonal_person")
        if not t & (TENSE | MOOD):
            missing.append("tense_or_mood")
    else:
        for name, values in (("person",PERSON),("number",NUMBER)):
            if not t & values:
                missing.append(name)
        expected = agreement_gender(surface,t)
        gender_required = bool(t & {"past","pluperfect","conditional"}) or ("future" in t and expected is not None)
        if gender_required:
            if not t & GENDER:
                missing.append("gender")
            elif expected and expected not in t:
                conflicts.append("gender_rule_disagreement")
        elif "future" in t:
            # An unrecognized construction is not evidence of non-applicability.
            if surface.split() and surface.split()[0] in {"będę","będziesz","będzie","będziemy","będziecie","będą"}:
                if surface.rstrip().removesuffix(" się").endswith(("ć","c")):
                    na.append("gender")
                else:
                    return {"category":"future_construction_unmodeled","missing":missing,"conflicts":conflicts,"not_applicable":na}
            else:
                na.append("gender")
        else:
            na.append("gender")
        if ("singular" in t and t & {"virile","nonvirile"}) or ("plural" in t and t & {"masculine","feminine","neuter"}):
            conflicts.append("gender_number")
    return {"category":"finite", "missing":missing,"conflicts":conflicts,"not_applicable":na}


def tally(counter, assessment):
    counter["rows"] += 1
    category = assessment["category"]
    counter["category:"+category] += 1
    if assessment["missing"]:
        counter["rows_missing"] += 1
    if assessment["conflicts"]:
        counter["rows_conflicting"] += 1
    if category == "finite" and not assessment["missing"] and not assessment["conflicts"]:
        counter["finite_complete"] += 1
    for dimension in assessment["missing"]:
        counter["missing:"+dimension] += 1
    for dimension in assessment["conflicts"]:
        counter["conflict:"+dimension] += 1
    for dimension in assessment["not_applicable"]:
        counter["not_applicable:"+dimension] += 1
