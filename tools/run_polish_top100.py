#!/usr/bin/env python3
"""Read-only quality checks on frequent Polish spellings in a local build."""
from collections import Counter
from contextlib import closing
import argparse
import json
from pathlib import Path
import time
import zipfile

from build_hybrid_staging import SCHEMA, options, suggest
from export_polish_diagnostics import SAMPLE_TITLES
from polish_entry_grammar import SCHEMA as GRAMMAR, tables_for
from polish_entry_reader import reader, reverse_candidates
from polish_progress import live_panel, track, verified_digest
from polish_reference_paradigms import sha
from polish_sgjp_coverage import readonly

LIST=Path(__file__).with_name("data")/"pl-top100.json"
# Independent expected routes. Never use these to create a link in the reader.
EXPECT={
    **{word:["być"] for word in "jest są jestem był była było będzie byłem byłam byliśmy byłyśmy".split()},
    **{word:["mieć"] for word in ("mam","ma")},
    "wiem":["wiedzieć"],"roku":["rok"],"lat":["rok"],"mnie":["ja"],"mi":["ja"],
    "tym":["ten"],"tego":["ten"],"tych":["ten"],"nas":["my"],"które":["który"],
    "takie":["taki"],"ludzi":["człowiek","ludzie"],"ludzie":["człowiek"],
    "domu":["dom"],"kobiet":["kobieta"],"psa":["pies"],"znaniu":["znanie"],
}
# Check meaningful readings even when a letter or another homograph also exists.
EXPECTED_POS={"i":"conj","w":"prep","z":"prep","do":"prep","o":"prep","a":"conj",
              "być":"verb","się":"pron","ten":"pron","dom":"noun","znanie":"noun"}
CASES="nominative genitive dative accusative instrumental locative vocative".split()


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def words():
    values=load(LIST)["words"]
    if len(set(values))!=100 or len(values)!=100 or not all(w.isalpha() for w in values):
        raise ValueError("Invalid frequency sample")
    return values


def grammar_checks(lookup, grammar):
    """Small independent controls for tables and homographs."""
    def has(title,pos,table,required):
        for r in lookup(title):
            if r["pos"]!=pos:continue
            for t in tables_for(grammar,r["id"]):
                if t["table"]!=table:continue
                if all(any(slot.items()<=cell["slot"].items() and
                           any(f["form"]==word for f in cell["forms"])
                           for cell in t["cells"]) for word,slot in required):
                    return True
        return False
    results={}
    for name,forms in [("present","jestem jesteś jest jesteśmy jesteście są")]:
        check=[(w,{"number":"singular" if i<3 else "plural","person":("first-person","second-person","third-person")[i%3]})
               for i,w in enumerate(forms.split())]
        results["być_"+name]=has("być","verb",name,check)
    results["być_past"]=has("być","verb","past",[
        (w,{"number":n,"person":p+"-person","gender":g})
        for w,n,p,g in [("byłem","singular","first","masculine"),("byłam","singular","first","feminine"),
                         ("było","singular","third","neuter"),("byliśmy","plural","first","virile"),
                         ("byłyśmy","plural","first","nonvirile")]])
    results["znanie_cases"]=has("znanie","noun","verbal-noun",[
        (form,{"case":case,"number":"singular"}) for case,form in
        zip(CASES,"znanie znania znaniu znanie znaniem znaniu znanie".split(),strict=True)])
    results["dobry_adj"]=has("dobry","adj","adjective",[("dobra",{"gender":"feminine","case":"nominative"})])
    results["dobry_noun"]=has("dobry","noun","noun",[("dobrego",{"number":"singular","case":"genitive"})])
    return results


def probe(db, grammar, sample, *, expected=EXPECT):
    start=time.perf_counter()
    lookup=reader(db)
    def one(word):
        hits=suggest(db,word,20)
        entries=lookup(word)
        direct=[r for r in entries if r["definitions"]]
        targets={t for r in entries for t in r["targets"] if t!=word}
        reached={t:sorted({r["edition"] for r in lookup(t) if r["definitions"]}) for t in sorted(targets)}
        usable={t for t,eds in reached.items() if eds}
        editions=sorted({r["edition"] for r in direct})
        flags=[]
        if not entries:flags.append("missing_exact_title")
        if word not in hits:flags.append("missing_exact_suggestion")
        if not direct and not usable:flags.append("no_definition_or_one_step_route")
        if word in expected and not (set(expected[word]) & usable):flags.append("expected_lemma_not_reached")
        if word in EXPECTED_POS and not any(r["pos"]==EXPECTED_POS[word] for r in direct):flags.append("expected_reading_missing")
        raw=options(db,word)
        if len(editions)==2 and any(options(db,word,ed)["selected"]!=ed for ed in editions):
            flags.append("edition_switch_failed")
        return {"word":word,"issues":flags,"direct":editions,"raw_lexical":raw["lexical_definition_editions"],
                "suggestion_rank":hits.index(word)+1 if word in hits else None,
                "entries":len(entries),"targets":reached,"expected_any":expected.get(word,[]),
                "resolved":"direct" if direct else "via_lemma" if usable else "unresolved",
                "ipa_present":any(r["pronunciations"] for r in entries),
                "linked_tables":sum(bool(tables_for(grammar,r["id"])) for r in entries),
                "adjustments":[{"edition":r["edition"],"pos":r["pos"],"rules":r["corrected"],
                                "targets":r["targets"]} for r in entries if r["corrected"]],
                "preview":[{"edition":r["edition"],"pos":r["pos"],"definition":r["definitions"][0][:180]}
                           for r in direct]}
    rows=[one(w) for w in track(sample,"Palavras frequentes",len(sample),"consultas",1)]
    elapsed=time.perf_counter()-start
    controls=[one(w) for w in SAMPLE_TITLES if w not in sample]
    table_results=grammar_checks(lookup,grammar)
    investigate={r["word"] for r in rows+controls if r["resolved"]=="unresolved" or
                 "expected_lemma_not_reached" in r["issues"]}
    scan_start=time.perf_counter()
    additional=reverse_candidates(db,investigate)
    for r in rows+controls:
        r["alternate_form_evidence"]=additional.get(r["word"],[])
        r["alternate_expected_match"]=bool(set(r["expected_any"]) &
                                            {x["lemma"] for x in r["alternate_form_evidence"]})
    scan_time=time.perf_counter()-scan_start
    return {"schema":"linguawiki.frequency-test.v1","sample_size":len(rows),
            "frequency_scope":"wordfreq 3.1.1 pl large, alphabetic spellings, inflections retained",
            "measurement":"Python/SQLite; direct or explicit one-hop access; no semantic or Android assertion",
            "reverse_scan_seconds":round(scan_time,6),"sample_seconds":round(elapsed,6),"exact_titles":sum(bool(r["entries"]) for r in rows),
            "exact_in_first_20":sum(bool(r["suggestion_rank"]) for r in rows),
            "resolution":dict(Counter(r["resolved"] for r in rows)),
            "issues":dict(Counter(i for r in rows for i in r["issues"])),
            "passed":sum(not r["issues"] for r in rows),"review":[r["word"] for r in rows if r["issues"]],
            "ipa_present":sum(r["ipa_present"] for r in rows),
            "cases":rows,"extra_controls":controls,"grammar_controls":table_results}


def find_pair(work):
    candidates=sorted((work/"entry-grammar").glob("*/checkpoint.json"),
                      key=lambda p:p.stat().st_mtime_ns,reverse=True)
    if not candidates:raise ValueError("Run run_polish_entry_grammar.py first")
    checkpoint=candidates[0]
    grammar=checkpoint.parent/"grammar.sqlite"
    report=checkpoint.parent/"entry-grammar.json"
    manifest=load(checkpoint)
    if manifest["key"]!=checkpoint.parent.name or sha(report)!=manifest["report_sha256"]:
        raise ValueError("Grammar report mismatch")
    info=load(report)
    generation=info["generation"]
    if len(generation)!=64 or any(c not in "0123456789abcdef" for c in generation):
        raise ValueError("Invalid source generation")
    hybrid=work/"processing/hybrid-generations"/generation/"hybrid.sqlite"
    ledger=load(hybrid.parent/"checkpoint.json")
    if (ledger.get("full_candidate_scope") is not True or ledger["signature"]!=generation
        or info["hybrid_sha256"]!=ledger["outputs"]["hybrid.sqlite"]
        or verified_digest(hybrid,"Base híbrida")!=info["hybrid_sha256"]
        or verified_digest(grammar,"Índice gramatical")!=info["database_sha256"]):
        raise ValueError("Database identity mismatch")
    return hybrid,grammar,info


def run(work,destination):
    start=time.perf_counter()
    hybrid,grammar,info=find_pair(work)
    checked=time.perf_counter()
    with closing(readonly(hybrid)) as db,closing(readonly(grammar)) as g:
        meta=dict(g.execute("SELECT key,value FROM meta"))
        if (meta["hybrid_sha256"]!=info["hybrid_sha256"] or meta["schema"]!=GRAMMAR or
                db.execute("SELECT value FROM meta WHERE key='schema'").fetchone()!=(SCHEMA,)):
            raise ValueError("Unexpected database pair")
        result=probe(db,g,words())
    result.update(generation=info["generation"],grammar_sha256=info["database_sha256"],
                  list_sha256=sha(LIST),verification_seconds=round(checked-start,5),
                  elapsed_before_zip=round(time.perf_counter()-start,5))
    data=json.dumps(result,ensure_ascii=False,indent=2).encode()
    if destination.exists():
        # Never clobber a previous review. Keep a separate timestamped run.
        destination=destination.with_name(destination.stem+"-"+str(time.time_ns())+".zip")
    with zipfile.ZipFile(destination,"x",compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("top100.json",data)
    with zipfile.ZipFile(destination) as z:
        if z.read("top100.json")!=data:raise ValueError("Report validation failed")
    return result,destination


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work",type=Path,default=Path.home()/"LinguaWiki-local")
    parser.add_argument("--report",type=Path,default=Path.home()/"LinguaWiki-top100-relatorio.zip")
    args=parser.parse_args()
    try:
        with live_panel():
            r,dst=run(args.work.expanduser().resolve(),args.report.expanduser().resolve())
        print(f"Consultas: {r['sample_seconds']:.3f}s | Verificação dos arquivos: {r['verification_seconds']:.2f}s")
        print(f"Conferência adicional de flexões: {r['reverse_scan_seconds']:.2f}s")
        print(f"Sem alertas automáticos: {r['passed']}/100 | Revisar: {', '.join(r['review']) or 'nenhuma'}")
        print(f"Relatório: {dst}")
    except (OSError,ValueError,KeyError,zipfile.BadZipFile) as exc:
        parser.exit(1,f"ERROR: {exc}\n")


if __name__=="__main__":
    main()
