#!/usr/bin/env python3
"""Three-line display, live counters and read-only watcher for local builds."""
from __future__ import annotations

import argparse
import gzip
import hashlib
import os
import shutil
import sys
from contextlib import contextmanager
import json
from pathlib import Path
import re
import threading
import time


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def duration(seconds):
    if seconds < 60:
        return f"{max(0, round(seconds))}s"
    minutes = max(1, round(seconds / 60))
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes:02d}min" if hours else f"{minutes}min"


def bar(done, total, width=24):
    if total <= 0:
        return "[aguardando]"
    filled = min(width, max(0, done * width // total))
    percent = 100.0 if done >= total else min(99.9, 100 * done / total)
    return f"[{'#' * filled}{'-' * (width - filled)}] {percent:.1f}%"


def extraction_status(prepared, chunk_size, now=None):
    """Count committed shard metadata, never the largest shard index."""
    prep = prepared / "prepare.json"
    if not prep.is_file():
        return None
    total = read_json(prep)["candidate_count"]
    shards = (total + chunk_size - 1) // chunk_size
    now = time.time() if now is None else now
    receipts = []
    records = failures = 0
    for meta in (prepared / "shards").glob("*.json"):
        if not re.fullmatch(r"\d{6,}\.json", meta.name):
            continue
        i = int(meta.stem)
        if not 0 <= i < shards:
            continue
        if not all(meta.with_name(meta.stem + suffix).is_file()
                   for suffix in (".jsonl.gz", ".diagnostics.jsonl.gz")):
            continue
        data = read_json(meta)
        expected = min(chunk_size, total - i * chunk_size)
        if data["page_count"] != expected:
            continue
        receipts.append((meta.stat().st_mtime, expected))
        records += data["records"]
        issues = data.get("status", {})
        failures += issues.get("exception", 0) + issues.get("missing_source_page", 0)
    pages = sum(count for _, count in receipts)
    # Recent completed-page throughput; include idle time inside the window.
    # A pause/resume or varied page complexity can change it substantially.
    window = 300
    recent = [(stamp, count) for stamp, count in receipts if now - window <= stamp <= now]
    eta = None
    if receipts and len(recent) >= 3 and pages < total:
        oldest = min(stamp for stamp, _ in receipts)
        elapsed = min(window, now - oldest)
        count = sum(count for _, count in recent)
        if oldest >= now - window:
            count -= min(receipts)[1]  # first completion starts the observed interval
        if elapsed >= 60 and count > 0 and now - max(stamp for stamp, _ in recent) < 120:
            eta = (total - pages) * elapsed / count
    return {"pages": pages, "total": total, "shards": len(receipts),
            "total_shards": shards, "records": records, "failures": failures, "eta": eta}


def number(n):
    return f"{n:,}".replace(",", ".")


def extraction_line(label, state):
    line = (f"{label} {bar(state['pages'], state['total'])}\n"
            f"{number(state['shards'])}/{number(state['total_shards'])} lotes | "
            f"{number(state['pages'])}/{number(state['total'])} páginas | "
            f"{number(state['records'])} registros")
    if state["failures"]:
        line += f" | {state['failures']} falhas"
    return line + "\n" + remaining(state["eta"], state["pages"] == state["total"])


def remaining(eta, complete=False):
    if complete:
        return "Etapa concluída"
    return "Restante da etapa ~ " + duration(eta) if eta is not None else "Calculando tempo restante da etapa"


class Panel:
    """Own exactly three rows on a compatible terminal. Logs stay plain."""
    def __init__(self, stream=None, started=None):
        self.stream = stream or sys.stdout
        self.tty = self.stream.isatty() and os.environ.get("TERM") != "dumb"
        self.started = started if started is not None else time.monotonic()
        self.drawn = False
        self.previous = None
        self.last = -float("inf")

    def draw(self, message, force=False):
        now = time.monotonic()
        rows = message.splitlines()[:3]
        rows += [""] * (3-len(rows))
        rows[2] = "Decorrido " + duration(now-self.started) + (" | "+rows[2] if rows[2] else "")
        if self.tty:
            width = max(1,shutil.get_terminal_size().columns-1)
            if (getattr(self.stream,"encoding","") or "").lower().replace("-","")=="utf8":
                rows[0] = re.sub(r"\[([#-]+)\]",lambda m: m[1].replace("#","█").replace("-","░"),rows[0])
            clean = [r if len(r)<=width else r[:width-1]+"…" for r in rows]
            self.stream.write(("\x1b[2A" if self.drawn else "") +
                              "\n".join("\r\x1b[2K"+r for r in clean))
            self.drawn = True
        else:
            label = rows[0].split(" [")[0]
            if not force and label == self.previous and now-self.last < 30:
                return
            self.previous, self.last = label, now
            self.stream.write(" | ".join(r for r in rows if r)+"\n")
        self.stream.flush()

    def close(self):
        if self.drawn:
            self.stream.write("\n")
            self.stream.flush()
            self.drawn = False


_panel = None
_path = os.environ.get("LINGUAWIKI_PROGRESS_FILE")


@contextmanager
def live_panel():
    global _panel
    previous = _panel
    _panel = Panel()
    try:
        yield _panel
    finally:
        _panel.close()
        _panel = previous


_phase = ""


def phase(index, count):
    global _phase
    _phase = f"{index}/{count} · " if index else ""


def emit(message, force=False):
    message = _phase + message
    if _panel:
        _panel.draw(message, force)
    elif _path:
        path = Path(_path)
        tmp = path.with_suffix(".partial")
        tmp.write_text(message,encoding="utf-8")
        tmp.replace(path)


class CounterProgress:
    """ETA for the current pass from observations since this pass started."""
    def __init__(self, label, total, unit):
        self.label, self.total, self.unit = label,total,unit
        self.start = self.last = time.monotonic()
        self.update(0, force=True)

    def update(self, done, force=False):
        now = time.monotonic()
        if not force and now-self.last < 1:
            return
        self.last = now
        elapsed = now-self.start
        complete = self.total is not None and done==self.total
        eta = None
        if self.total and 0 < done < self.total and elapsed >= 3:
            eta = (self.total-done)*elapsed/done
        tally = number(done) + ("/"+number(self.total) if self.total is not None else "")
        meter = bar(done,self.total) if self.total else ("[concluído]" if complete else "[em andamento]")
        emit(f"{self.label} {meter}\n{tally} {self.unit}\n{remaining(eta,complete)}",force)


def track(items, label, total, unit="registros", step=1000):
    if not (_panel or _path):
        yield from items
        return
    progress = CounterProgress(label,total,unit)
    done = 0
    for item in items:
        yield item
        done += 1
        if done%step==0:
            progress.update(done)
    progress.update(done,force=True)


def compressed_lines(path, label):
    """Measure compressed bytes actually consumed, including the gzip header."""
    size = Path(path).stat().st_size
    with open(path,"rb") as raw, gzip.open(raw,"rt",encoding="utf8") as source:
        progress = CounterProgress(label,size,"bytes comprimidos")
        for i,line in enumerate(source,1):
            yield line
            if i%10000==0:
                progress.update(min(size-1,raw.tell()))
        progress.update(size,force=True)


def verified_digest(path, label):
    size = path.stat().st_size
    progress = CounterProgress(label,size,"bytes")
    checksum = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda:stream.read(2**20),b""):
            checksum.update(block)
            progress.update(stream.tell())
    progress.update(size,force=True)
    return checksum.hexdigest()


def status(work, chunk_size=400, now=None):
    signal = work / "progress.txt"
    if signal.is_file():
        return signal.read_text(encoding="utf-8")
    root = work / "processing"
    pl_dir = root / "pl-prepared"
    recovered = root / "en-repair" / "augmented" / "prepared"
    en_dir = recovered if (recovered / "prepare.json").is_file() else root / "en-prepared"
    pl = extraction_status(pl_dir, chunk_size, now)
    en = extraction_status(en_dir, chunk_size, now)
    output = root / "hybrid-generations"
    # These files are stage markers, not a time-weighted overall percentage.
    temporary = sorted(output.glob(".hybrid-*"), key=lambda p: p.stat().st_mtime, reverse=True)
    if temporary:
        current = temporary[0]
        markers = (
            ("benchmark.json", "Verificação dos artefatos e checkpoint final"),
            ("hybrid.json", "Testes de desempenho e leitura do SQLite"),
            ("dependencies.json", "Construção e validação do banco híbrido SQLite"),
            ("reference.json", "Auditoria de dependências"),
            ("forms.json", "Cruzamento morfológico com SGJP"),
            ("en.json", "Análise das formas gramaticais"),
        )
        phase = next((label for name, label in markers if (current / name).is_file()),
                     "Consolidação dos lotes extraídos")
        return f"{phase}\nExtração concluída"
    if pl and en and pl["pages"] == pl["total"] and en["pages"] == en["total"]:
        for checkpoint in output.glob("*/checkpoint.json"):
            if read_json(checkpoint).get("full_candidate_scope") is True:
                return "Geração integral concluída presente — relatórios e SQLite disponíveis"
        return "Extração 100% | Verificando lotes e preparando cruzamento / banco híbrido"
    if (en and en["shards"]) or (pl and pl["shards"]):
        if en and ((pl and pl["pages"] == pl["total"]) or en["shards"]):
            return extraction_line("Extração EN", en)
        return extraction_line("Extração PL", pl)
    if not (root / "pl-staged" / "manifest.json").is_file():
        return "Preparação: downloads, ambiente ou filtragem do XML polonês"
    plan_path = work / "source-plan.json"
    if plan_path.is_file():
        files = read_json(plan_path)["en"]["files"]
        done = sum((root / "en-parts" / (f["name"] + ".json")).is_file() for f in files)
        if done < len(files):
            return f"Filtragem XML inglês {bar(done, len(files))}\n{done}/{len(files)} partes"
    if pl is None or en is None:
        return "Preparação dos XMLs selecionados e dos bancos do extrator"
    repair_report = root / "en-repair" / "recovery" / "report.json"
    if not repair_report.is_file() or (read_json(repair_report).get("recovered") and en_dir != recovered):
        return "Recuperação de dependências do Wiktionary inglês (sem ETA confiável)"
    return extraction_line("Extração PL", pl)


def safe_status(work, chunk_size):
    try:
        return status(work, chunk_size)
    except (OSError, ValueError, KeyError, TypeError):
        return "Atualizando estado do processamento..."


@contextmanager
def monitor(work, chunk_size, interval=2, started=None):
    """Own the transient progress file outside the verified generation."""
    stop = threading.Event()
    signal = work / "progress.txt"
    signal.unlink(missing_ok=True)
    panel = Panel(started=started)

    def worker():
        while not stop.is_set():
            panel.draw(safe_status(work, chunk_size))
            stop.wait(interval if signal.exists() else max(interval, 8))

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    try:
        yield panel
    finally:
        stop.set()
        thread.join()
        if signal.is_file():
            panel.draw(safe_status(work, chunk_size),force=True)
        panel.close()
        signal.unlink(missing_ok=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--work", type=Path, default=Path.home() / "LinguaWiki-local")
    p.add_argument("--chunk-size", type=int, default=400)
    p.add_argument("--watch", action="store_true")
    p.add_argument("--interval", type=float, default=15)
    a = p.parse_args()
    if a.chunk_size < 1 or a.interval <= 0:
        p.error("Positive chunk size and interval required")
    panel = Panel()
    try:
        while True:
            panel.draw(safe_status(a.work.expanduser(), a.chunk_size),force=True)
            if not a.watch:
                break
            time.sleep(a.interval)
    except KeyboardInterrupt:
        pass
    finally:
        panel.close()


if __name__ == "__main__":
    main()
