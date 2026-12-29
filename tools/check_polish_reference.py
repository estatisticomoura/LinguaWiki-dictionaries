#!/usr/bin/env python3
"""Small transparent standard-form regression benchmark (not overall accuracy).
Requires all selected grammatical tags in the same attested table row.
No AI or online requests; compare raw and enriched files with same fixtures.
"""
import argparse
import json
from pathlib import Path
from build_dictionary_pack import records, real_senses
from polish_declension import tags as nominal_tags
from polish_morphology import grammar, surfaces

# Representative modern standard forms; not exhaustive paradigms.
# Each entry is (part of speech, lemma, surface, required tags).
REFERENCE = []
def add(pos, lemma, surface, tag_string):
    REFERENCE.append((pos, lemma, surface, set(tag_string.split())))

for word, person, gender in [
    ("byłem","first-person","masculine"),("byłam","first-person","feminine"),
    ("byłeś","second-person","masculine"),("byłaś","second-person","feminine"),
    ("był","third-person","masculine"),("była","third-person","feminine"),
    ("było","third-person","neuter")]:
    add("verb","być",word,f"past singular {person} {gender}")
for word, person, gender in [
    ("byliśmy","first-person","virile"),("byłyśmy","first-person","nonvirile"),
    ("byliście","second-person","virile"),("byłyście","second-person","nonvirile"),
    ("byli","third-person","virile"),("były","third-person","nonvirile")]:
    add("verb","być",word,f"past plural {person} {gender}")
for word, person, number in [
    ("jestem","first-person","singular"),("jesteś","second-person","singular"),
    ("jest","third-person","singular"),("jesteśmy","first-person","plural"),
    ("jesteście","second-person","plural"),("są","third-person","plural")]:
    add("verb","być",word,f"present {person} {number}")
for lemma, items in [
    ("robić",[("robiłem","past singular first-person masculine"),("robiłam","past singular first-person feminine"),
              ("robiliśmy","past plural first-person virile"),("robiłyśmy","past plural first-person nonvirile"),
              ("będę robił","future singular first-person masculine"),("będę robiła","future singular first-person feminine"),
              ("robiłbym","conditional singular first-person masculine"),("robiłabym","conditional singular first-person feminine")]),
    ("czytać",[("czytałem","past singular first-person masculine"),("czytałam","past singular first-person feminine"),
               ("czytałoby","conditional singular third-person neuter"),("będą czytały","future plural third-person nonvirile")])]:
    for surface, shape in items:
        add("verb",lemma,surface,shape)
for lemma, singular, plural in [
    ("dom",["dom","domu","domowi","dom","domem","domu","domu"],
     ["domy","domów","domom","domy","domami","domach","domy"]),
    ("kobieta",["kobieta","kobiety","kobiecie","kobietę","kobietą","kobiecie","kobieto"],
     ["kobiety","kobiet","kobietom","kobiety","kobietami","kobietach","kobiety"])]:
    for number, forms in (("singular",singular),("plural",plural)):
        for case,surface in zip(("nominative","genitive","dative","accusative","instrumental","locative","vocative"),forms):
            add("noun",lemma,surface,f"{case} {number}")


STAGE4_REFERENCE = [
    ("adj","dobry","dobry",{"nominative","singular","masculine"}),
    ("adj","dobry","dobry",{"vocative","singular","masculine"}),
    ("adj","dobry","dobry",{"accusative","singular","masculine","inanimate"}),
    ("adj","dobry","lepszy",{"comparative","nominative","singular","masculine"}),
    ("adj","dobry","najlepsza",{"superlative","nominative","singular","feminine"}),
    ("verb","czytać","byłbym czytał",{"conditional","first-person","singular","masculine"}),
    ("verb","czytać","byłybyście czytały",{"conditional","second-person","plural","nonvirile"}),
    ("verb","czytać","czytająca",{"participle","active","singular","feminine"}),
    ("verb","czytać","czytając",{"participle","adverbial","contemporary"}),
]

STAGE5_REFERENCE = [
    ("pron","ten","ten",{"nominative","singular","masculine"}),
    ("pron","ten","tę",{"accusative","singular","feminine"}),
    ("pron","ten","tego",{"genitive","singular","neuter"}),
    ("pron","ten","tym",{"dative","plural","virile"}),
    ("pron","ten","tymi",{"instrumental","plural","nonvirile"}),
    ("pron","mój","mój",{"nominative","singular","masculine"}),
    ("pron","mój","moja",{"nominative","singular","feminine"}),
    ("pron","mój","mojego",{"genitive","singular","neuter"}),
    ("pron","mój","moich",{"genitive","plural","virile"}),
    ("pron","mój","moimi",{"instrumental","plural","nonvirile"}),
    ("verb","czytać","czytająca",{"participle","active","feminine","singular","nominative"}),
    ("verb","czytać","czytający",{"participle","active","virile","plural","nominative"}),
    ("verb","czytać","czytający",{"participle","active","masculine","singular","accusative","inanimate"}),
    ("verb","czytać","czytany",{"participle","passive","masculine","singular","nominative"}),
]

def evaluate(path,stage4=False,stage5=False):
    found={}
    reference=REFERENCE+STAGE4_REFERENCE+STAGE5_REFERENCE if stage5 else REFERENCE+STAGE4_REFERENCE if stage4 else REFERENCE
    keys={(p,l) for p,l,_,_ in reference}
    for rec in records(path,"pl"):
        key=(rec.get("pos"),rec.get("word"))
        if key not in keys or not real_senses(rec):
            continue
        found.setdefault(key,[]).append(rec.get("forms") or [])
    results=[]
    for pos,lemma,surface,required in reference:
        count=0
        total=len(found.get((pos,lemma),[]))
        normalize=(lambda raw: set(raw)|grammar(raw)) if pos=="verb" and (stage4 or stage5) else grammar if pos=="verb" else nominal_tags
        for table in found.get((pos,lemma),[]):
            if any(surface in surfaces(f.get("form")) and required <= normalize(f.get("tags") or []) for f in table):
                count+=1
        results.append({"pos":pos,"lemma":lemma,"surface":surface,"required":sorted(required),
                        "matching_records":count,"lexical_records":total,"pass":count>0})
    return {"benchmark":"selected_standard_forms_v3" if stage5 else "selected_standard_forms_v2" if stage4 else "selected_standard_forms_v1","checks":len(results),
            "passed":sum(r["pass"] for r in results),"results":results,
            "warning":"Small hand-authored regression sample, not an independent accuracy estimate."}


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("input",type=Path)
    p.add_argument("--stage4",action="store_true")
    p.add_argument("--stage5",action="store_true")
    a=p.parse_args()
    print(json.dumps(evaluate(a.input,a.stage4,a.stage5),ensure_ascii=False,indent=2))
