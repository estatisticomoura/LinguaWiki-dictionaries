"""Count exact SGJP headword spellings against both local lexical editions."""
from collections import Counter, defaultdict
from contextlib import closing
import json
import sqlite3
import zipfile

from polish_progress import track, verified_digest, emit
from polish_reference_paradigms import SCHEMA, sha


def readonly(path):
    return sqlite3.connect(path.resolve().as_uri()+"?mode=ro&immutable=1", uri=True)


def measure(index, hybrid):
    """Compare NFC keys without folding case, stripping accents or equating senses."""
    with closing(readonly(index)) as ref, closing(readonly(hybrid)) as db:
        if ref.execute("SELECT value FROM metadata WHERE key='schema'").fetchone() != (SCHEMA,):
            raise ValueError("Unexpected SGJP schema")
        if db.execute("SELECT value FROM meta WHERE key='schema'").fetchone() != ("linguawiki.hybrid-staging.v1",):
            raise ValueError("Unexpected hybrid schema")
        total = db.execute("SELECT count(*) FROM title").fetchone()[0]
        lemmas = dict(ref.execute("SELECT lemma,sum(length(payload)) FROM segment GROUP BY lemma"))
        # One value per distinct SGJP spelling, irrespective of homograph count.
        matches = {}
        rows = db.execute("""SELECT t.exact_key,
            max(CASE WHEN r.edition='pl' AND r.lexical_senses>0 THEN 1 ELSE 0 END),
            max(CASE WHEN r.edition='en' AND r.lexical_senses>0 THEN 1 ELSE 0 END)
            FROM title t JOIN record r ON t.id=r.title_id GROUP BY t.id""")
        checked = 0
        for key,pl,en in track(rows,"SGJP · cobertura dos títulos",total,"títulos"):
            checked += 1
            if key in lemmas:
                matches[key] = ("both" if pl and en else "pl_only" if pl else
                                "en_only" if en else "present_without_lexical_definition")
        if checked != total:
            raise ValueError("Hybrid titles without records")
        counts, sizes = Counter(), Counter()
        examples = defaultdict(list)
        for key, size in track(lemmas.items(),"SGJP · comparação",len(lemmas),"grafias"):
            bucket = matches.get(key,"absent_from_hybrid")
            counts[bucket] += 1
            sizes[bucket] += size
            if len(examples[bucket]) < 10 and key.islower() and key.isalpha():
                examples[bucket].append(key)
        return {"schema":"linguawiki.sgjp-title-coverage.v1","release_ready":False,
                "scope":"Distinct NFC SGJP lemma spellings, including names. Exact title matches only. "
                        "No claim of sense or POS equivalence. Examples are alphabetical. "
                        "Compressed segment bytes exclude indexes, metadata and SQLite overhead.",
                "sgjp_lexeme_ids":ref.execute("SELECT count(DISTINCT identifier) FROM segment").fetchone()[0],
                "sgjp_distinct_spellings":len(lemmas),"hybrid_titles":total,
                "spellings":{key:counts[key] for key in ("absent_from_hybrid","present_without_lexical_definition",
                                                         "pl_only","en_only","both")},
                "compressed_payload_bytes":dict(sizes),"examples":dict(examples),
                "reference_index_bytes":index.stat().st_size}


def export_coverage(work, stage, destination):
    """Package the original small reports and an additional coverage report."""
    info = json.loads((stage/"stage14.json").read_text())
    generation = work/"processing/hybrid-generations"/info["source_generation"]
    checkpoint = json.loads((generation/"checkpoint.json").read_text())
    hybrid = generation/"hybrid.sqlite"
    if (checkpoint["signature"] != generation.name or not checkpoint["full_candidate_scope"] or
            verified_digest(hybrid,"Cobertura · verificação do SQLite") != checkpoint["outputs"]["hybrid.sqlite"]):
        raise ValueError("Hybrid checkpoint mismatch")
    index = stage/"sgjp-paradigms.sqlite"
    if sha(index) != info["outputs"][index.name]:
        raise ValueError("SGJP index mismatch")
    report = measure(index,hybrid)
    report.update({"generation":generation.name,"stage14":info["signature"],
                   "sgjp_index_sha256":info["outputs"][index.name],
                   "hybrid_sha256":checkpoint["outputs"]["hybrid.sqlite"]})
    emit("Preparando o relatório de cobertura")
    files = {name:(stage/name).read_bytes() for name in
             ("sgjp-paradigms.json","supplementary-audit.json","paradigm-samples.json")}
    files["sgjp-coverage.json"] = (json.dumps(report,ensure_ascii=False,indent=2)+"\n").encode()
    if destination.exists():
        with zipfile.ZipFile(destination) as old:
            if set(old.namelist())!=set(files) or any(old.read(n)!=v for n,v in files.items()):
                raise FileExistsError(f"Use --report with a new name: {destination}")
        return report
    with zipfile.ZipFile(destination,"x",compression=zipfile.ZIP_DEFLATED) as archive:
        for name,data in files.items():
            archive.writestr(name,data)
    with zipfile.ZipFile(destination) as archive:
        if archive.testzip() is not None:
            raise ValueError("Review ZIP integrity failed")
    return report
