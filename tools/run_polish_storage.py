#!/usr/bin/env python3
"""Stage 20.1: compare complete Polish offline layouts, preserving the original."""
import argparse
from collections import Counter
from contextlib import closing
import gzip
import hashlib
import json
import os
from pathlib import Path
import random
import shutil
import sqlite3
import tempfile
import time
import zipfile
import zlib

from polish_entry_grammar import tables_for
from polish_offline_pack import FORMAT, candidates
from polish_progress import CounterProgress, emit, live_panel, phase, track, verified_digest
from polish_storage import Reader, Zstd, build, metadata, verify
from run_polish_offline_pack import run as stage20, write_report
from run_polish_top500 import words

SIZES = (8,16,32,64,128)
VERSION = "linguawiki.storage-audit.v1"


def layouts(zstd):
    for codec in (["zlib","zstd"] if zstd else ["zlib"]):
        for kib in SIZES:
            yield (codec,kib,False)
        yield (codec,32,True)


def distribution(values):
    data = sorted(values)
    return {"n":len(data),"median_ms":round(data[len(data)//2]/1e6,5),
            "p95_ms":round(data[(95*len(data)-1)//100]/1e6,5)}


def timings(db, reader, ids, panel):
    reads,queries = [],[]
    ranks = []
    for repeat in range(3):
        reader.block.cache_clear()
        for rid in ids:
            start = time.perf_counter_ns()
            reader.by_id(rid)
            reads.append(time.perf_counter_ns()-start)
        reader.block.cache_clear()
        for word in panel:
            start = time.perf_counter_ns()
            hits = candidates(db,word)
            rows = reader.lookup(word)
            for target in sorted({t for row in rows for t in row.get("targets",[]) if t != word}):
                reader.lookup(target)
            queries.append(time.perf_counter_ns()-start)
            if not repeat:
                ranks.append(hits)
    return {"random_read":distribution(reads),"lookup":distribution(queries),
            "exact_first":sum(bool(h) and h[0]==w for h,w in zip(ranks,panel)),
            "suggestions_sha256":hashlib.sha256(json.dumps(ranks).encode()).hexdigest()}


def storage(db):
    try:
        return dict(db.execute("SELECT name,sum(pgsize) FROM dbstat GROUP BY name"))
    except sqlite3.OperationalError as exc:
        if "no such table" not in str(exc):
            raise
        return None


def inspect_source(db):
    total = db.execute("SELECT count(*) FROM entry").fetchone()[0]
    if not total:
        raise ValueError("Empty source pack")
    rng = random.Random(201)
    positions = set(rng.sample(range(total),min(total,1000)))
    ids = []
    reader = Reader(db)
    sizes = Counter()
    repeated = Counter()
    for i,row in enumerate(track(db.execute("SELECT * FROM entry ORDER BY id"),"Componentes do dicionário",total)):
        if i in positions:
            ids.append(row[0])
        raw = reader.raw(row)
        record = json.loads(raw)
        sizes["all_json_bytes"] += len(raw)
        sizes["compressed_bodies"] += len(row[-1])
        for key in ("forms","analyses","translations","senses","pronunciations","etymology","form_senses","targets"):
            if key in record:
                sizes[key] += len(json.dumps(record[key],ensure_ascii=False,separators=(",",":")).encode())
        repeated["source_forms"] += len(record.get("forms",[]))
    rng.shuffle(ids)
    # Count surface overlap only. Identical spelling need not mean identical analyses.
    links = db.execute("SELECT count(*) FROM link").fetchone()[0]
    repeated["linked_records"] = links
    chosen = set(rng.sample(range(links),min(links,2000)))
    for i,(rid,) in enumerate(db.execute("SELECT record_id FROM link ORDER BY record_id")):
        if i not in chosen:
            continue
        forms = {f["form"] for f in json.loads(reader.by_id(rid)).get("forms",[]) if f.get("form")}
        paradigm = {f["form"] for t in tables_for(db,rid) for cell in t["cells"] for f in cell["forms"]}
        repeated["sampled_records"] += 1
        repeated["distinct_surfaces_per_record"] += len(forms)
        repeated["also_in_paradigm"] += len(forms & paradigm)
    return ids,{"records":total,"body_bytes":dict(sizes),"surface_overlap":dict(repeated)}


def transport(path, zstd, save=None):
    """Measure complete streams. Check both by decoding, without retaining every download."""
    size = path.stat().st_size
    meter = CounterProgress("Simulando download",size,"bytes")
    compressor = zlib.compressobj(6,zlib.DEFLATED,31)
    decoder = zlib.decompressobj(31)
    digest,restored = hashlib.sha256(),hashlib.sha256()
    gz = zs = 0
    with path.open("rb") as f, (save.open("xb") if save else open(os.devnull,"wb")) as out:
        while True:
            raw = f.read(4*1024*1024)
            digest.update(raw)
            piece = compressor.compress(raw) if raw else compressor.flush()
            out.write(piece)
            gz += len(piece)
            restored.update(decoder.decompress(piece))
            if not raw:
                break
            if zstd:
                frame = zstd.compress(raw)
                if zstd.decompress(frame,len(raw)) != raw:
                    raise ValueError("Zstandard download mismatch")
                zs += len(frame)
            meter.update(f.tell())
    meter.update(size,force=True)
    if not decoder.eof or digest.digest()!=restored.digest():
        raise ValueError("Gzip verification failed")
    return {"sha256":digest.hexdigest(),"installed_bytes":size,"gzip_bytes":gz,
            "zstd_frames_bytes":zs if zstd else None}


def measure(path, ids, panel, zstd):
    from polish_sgjp_coverage import readonly
    emit("Medindo tempo das consultas",force=True)
    with closing(readonly(path)) as db:
        results = timings(db,Reader(db,zstd),ids,panel)
        results["storage_bytes"] = storage(db)
    return {**results,**transport(path,zstd)}


def save_json(path,data):
    with tempfile.NamedTemporaryFile(dir=path.parent,mode="w",encoding="utf8",delete=False) as f:
        json.dump(data,f,ensure_ascii=False,indent=2)
        tmp = Path(f.name)
    tmp.replace(path)


def compare(pack, root, zstd, baseline_report=None):
    from polish_sgjp_coverage import readonly
    panel = words()
    plans = list(layouts(zstd))

    def candidate(index):
        codec,kib,binary = plans[index]
        suffix = "-tokens" if binary else ""
        return folder/f"pl-hybrid-{codec}-{kib}k{suffix}.sqlite"

    phase(1,len(plans)+2)
    code = [Path(__file__),Path(__file__).with_name("polish_storage.py")]
    identity = {"source_sha256":verified_digest(pack,"Pacote original"),
                "program_sha256":hashlib.sha256(b"".join(p.read_bytes() for p in code)).hexdigest(),
                "zstd_version":zstd.version if zstd else None,"zlib_version":zlib.ZLIB_RUNTIME_VERSION,
                "panel":hashlib.sha256("\n".join(panel).encode()).hexdigest()}
    if baseline_report and baseline_report["sha256"] != identity["source_sha256"]:
        raise ValueError("Stage 20 package changed")
    key = hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()
    folder = root/key
    folder.mkdir(parents=True,exist_ok=True)
    checkpoint = folder/"progress.json"
    with closing(readonly(pack)) as src:
        if metadata(src).get("schema")!=FORMAT:
            raise ValueError("Use the original stage 20 database")
        if checkpoint.exists():
            state = json.loads(checkpoint.read_text(encoding="utf8"))
            if state["identity"]!=identity:
                raise ValueError("Checkpoint identity mismatch")
            best = state.get("best")
            if len(state["results"])>len(plans) or any(
                    (r["codec"],r["kib"],r["binary"])!=plans[i] for i,r in enumerate(state["results"])):
                raise ValueError("Checkpoint layouts changed")
            if best is not None and verified_digest(candidate(best),"Melhor variante")!=state["results"][best]["sha256"]:
                raise ValueError("Saved candidate changed")
        else:
            ids,components = inspect_source(src)
            baseline = measure(pack,ids,panel,zstd)
            if baseline["sha256"]!=identity["source_sha256"]:
                raise ValueError("Source changed during measurement")
            state = dict(schema=VERSION,identity=identity,baseline=baseline,components=components,
                         ids=ids,results=[],best=None,release_ready=False)
            save_json(checkpoint,state)
        for index,(codec,kib,binary) in enumerate(plans):
            if index < len(state["results"]):
                continue
            phase(index+2,len(plans)+2)
            label = f"{codec} {kib} KiB"+(" + códigos" if binary else "")
            emit(label,force=True)
            if shutil.disk_usage(folder).free < pack.stat().st_size:
                raise ValueError("Espaço livre insuficiente. Libere espaço e repita o comando para retomar.")
            start = time.monotonic()
            with tempfile.TemporaryDirectory(dir=folder,prefix=".variant-") as tmp:
                path = Path(tmp)/"layout.sqlite"
                build(src,path,kib,zstd if codec=="zstd" else None,binary)
                checked = verify(src,path,zstd)
                row = measure(path,state["ids"],panel,zstd)
                if row["suggestions_sha256"]!=state["baseline"]["suggestions_sha256"]:
                    raise ValueError("Search mismatch")
                row.update(codec=codec,kib=kib,binary=binary,verified_entries=checked,
                           elapsed_seconds=round(time.monotonic()-start,2))
                state["results"].append(row)
                previous = state["best"]
                if previous is None or row["installed_bytes"] < state["results"][previous]["installed_bytes"]:
                    path.replace(candidate(index))
                    state["best"] = index
                save_json(checkpoint,state)
                if previous is not None and previous!=state["best"]:
                    candidate(previous).unlink(missing_ok=True)
    phase(len(plans)+2,len(plans)+2)
    winner = candidate(state["best"])
    result = state["results"][state["best"]]
    archive = winner.with_suffix(".sqlite.gz")
    if not archive.exists():
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            dst = Path(tmp)/"package.gz"
            if transport(winner,None,dst)["sha256"]!=result["sha256"]:
                raise ValueError("Candidate changed")
            dst.replace(archive)
    check = hashlib.sha256()
    with gzip.open(archive,"rb") as f:
        for buf in iter(lambda:f.read(1024*1024),b""):
            check.update(buf)
    if check.hexdigest()!=result["sha256"] or archive.stat().st_size!=result["gzip_bytes"]:
        raise ValueError("Saved archive mismatch")
    report = {k:v for k,v in state.items() if k!="ids"}
    report["stage20"] = baseline_report
    report["candidate_file"] = winner.name
    report["variants_tested"] = len(plans)
    report["lookup_scope"] = "Python SQLite, 3 passes, top 500 plus one-hop definitions, no Android UI"
    report["savings_pct"] = {k:round(100*(1-result[k]/state["baseline"][k]),3)
                              for k in ("installed_bytes","gzip_bytes")}
    report["selection"] = "smallest installed verified candidate, experimental only"
    report["gzip_sha256"] = verified_digest(archive,"Download experimental")
    save_json(folder/"storage.json",report)
    phase(0,0)
    return report,winner


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--work",type=Path,default=Path.home()/"LinguaWiki-local")
    p.add_argument("--pack",type=Path,help="Existing stage 20 SQLite file (default: build or reuse automatically)")
    p.add_argument("--report",type=Path,default=Path.home()/"LinguaWiki-armazenamento-relatorio.zip")
    p.add_argument("--no-zstd",action="store_true")
    args = p.parse_args()
    work = args.work.expanduser().resolve()
    zstd = None
    if not args.no_zstd:
        try:
            zstd = Zstd()
        except (OSError,AttributeError):
            print("libzstd indisponível. Testando zlib e gzip.")
    try:
        with live_panel():
            baseline = None
            if args.pack:
                pack = args.pack.expanduser().resolve()
            else:
                with tempfile.TemporaryDirectory() as tmp:
                    baseline,pack,_ = stage20(work,Path(tmp)/"baseline.zip")
            report,winner = compare(pack,work/"storage-audit",zstd,baseline)
            dst = write_report(report,args.report.expanduser().resolve())
        print(f"Original preservado: {pack}")
        print(f"Menor variante experimental: {winner}")
        for label,row in [("Original",report["baseline"]),("Menor",report["results"][report["best"]])]:
            print(f"{label}: {row['installed_bytes']/1e6:.2f} MB instalados | gzip {row['gzip_bytes']/1e6:.2f} MB | p95 {row['lookup']['p95_ms']:.3f} ms")
        print(f"Download de teste: {winner.with_suffix('.sqlite.gz')}")
        print(f"Relatório: {dst}")
        if baseline and not baseline["tests"]["validation_passed"]:
            p.exit(2,"A etapa 20 apontou divergências. Veja o relatório combinado.\n")
    except (OSError,ValueError,sqlite3.Error,KeyError,zlib.error,zipfile.BadZipFile) as exc:
        p.exit(1,f"Erro: {exc}\n")


if __name__ == "__main__":
    main()
