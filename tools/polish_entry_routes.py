"""Conservative recovery of explicit clauses in mixed Polish headword templates."""
import re
from polish_headword_forms import parse_template

WORD = r"[^\W\d_]+"


def recover_clauses(title, pos, template):
    """Parse each clause independently. Unsupported qualified blocks remain excluded."""
    args = template.get("args") or {}
    target = str(args.get("2") or "")
    if not re.fullmatch(WORD+r"(?:,\s*"+WORD+")*", target):
        return []
    targets = re.split(r",\s*", target)
    lines = [line.strip() for line in str(template.get("expansion") or "").splitlines() if line.strip()]
    readings = []
    parent = None
    for line in lines[1:]:
        if line.startswith("# "):
            parent = None
            if line.endswith(":"):
                if line[2:-1] in {"inflection of "+t for t in targets}:
                    parent = line
                continue
            clause = line
        elif line.startswith("## ") and parent:
            clause = parent+"\n"+line
        else:
            continue
        original = clause
        usage = None
        if pos == "pron":
            match = re.match(r"^# \((after a preposition|unstressed|stressed)\) ", clause)
            if match:
                usage = match[1]
                clause = "# "+clause[match.end():]
        # Numerals can explicitly mark feminine in the plural.
        feminine = pos == "num" and " feminine plural of " in clause
        if feminine:
            clause = clause.replace(" feminine plural of ", " plural of ", 1)
        for lemma in targets:
            part = dict(template, args={**args,"2":lemma}, expansion=lines[0]+"\n"+clause)
            try:
                parsed = parse_template(title,pos,part,evidence_mode=True)
            except ValueError:
                continue
            for a in parsed:
                a["source_definition"] = original
                if usage:
                    a["usage"] = usage
                if feminine:
                    a["tags"] = sorted(set(a["tags"]) | {"feminine"})
                if a not in readings:
                    readings.append(a)
    return readings


def sense_targets(edition,sense,gloss):
    targets = {a["word"] for a in sense.get("form_of") or [] if a.get("word")}
    if not targets:
        return targets
    if edition == "en" and re.match(r"^(?:comparative|superlative) degree of ", gloss):
        return {part for t in targets for part in
                (t.split(" or ") if re.fullmatch(WORD+" or "+WORD,t) else [t])}
    if edition == "pl":
        if gloss.startswith("wyraz tworzący opisowy stopień "):
            return set()
        m = re.fullmatch(r"stopień (?:wyższy|najwyższy) od:? ("+WORD+r"(?:, "+WORD+r")*)(?:; .+)?",gloss)
        if m:
            return set(m[1].split(", "))
        m = re.match(r"^forma zaimka ("+WORD+r") stosowana w ",gloss)
        if m:
            return {m[1]}
    return targets
