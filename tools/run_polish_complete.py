#!/usr/bin/env python3
"""Restore and audit the entire Polish offline pipeline on a clean Debian/LMDE system."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

TOOLS = Path(__file__).resolve().parent
PACKAGES = ("git", "ca-certificates", "python3-venv", "python3-pip",
            "python3-dev", "build-essential", "pkg-config", "libxml2-dev",
            "libxslt1-dev", "zlib1g-dev", "libzstd1")


def system_packages(skip):
    if skip:
        return
    if not shutil.which("apt-get") or not shutil.which("dpkg-query"):
        raise RuntimeError("Instale os pré-requisitos do seu sistema e use --skip-system-packages.")
    missing = []
    for package in PACKAGES:
        result = subprocess.run(["dpkg-query", "-W", "-f=${Status}", package],
                                capture_output=True, text=True)
        if result.returncode or result.stdout != "install ok installed":
            missing.append(package)
    if missing:
        prefix = [] if os.geteuid() == 0 else ["sudo"]
        print("Dependências de sistema ausentes:", ", ".join(missing), flush=True)
        print("O apt pode solicitar a senha local do sudo.", flush=True)
        subprocess.run([*prefix, "apt-get", "update"], check=True)
        subprocess.run([*prefix, "apt-get", "install", "-y", *missing], check=True)


@contextmanager
def exclusive(work):
    work.mkdir(parents=True, exist_ok=True)
    with (work/".complete-run.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("Já existe um executor completo nesta pasta.") from exc
        yield


def check_zip(path):
    with zipfile.ZipFile(path) as archive:
        if not archive.namelist() or archive.testzip():
            raise ValueError(f"ZIP inválido: {path}")


def bundle(destination, reports, state):
    # Atomic publication; never replace an earlier report.
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        destination = destination.with_name(f"{destination.stem}-{time.time_ns()}.zip")
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        candidate = Path(tmp)/"report.zip"
        with zipfile.ZipFile(candidate, "x", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("execucao.json", json.dumps(state, ensure_ascii=False, indent=2))
            for report in reports:
                check_zip(report)
                archive.write(report, "relatorios/" + report.name, compress_type=zipfile.ZIP_STORED)
        check_zip(candidate)
        os.link(candidate, destination)
    return destination


def run(args):
    work = args.work.expanduser().resolve()
    output = args.report.expanduser().resolve()
    if output.suffix.lower() != ".zip":
        raise ValueError("--report deve terminar em .zip")
    started = datetime.now(timezone.utc).isoformat()
    state = {"schema": "linguawiki.complete-local.v1", "started_utc": started, "stages": []}
    reports = []
    env = {**os.environ, "PYTHONUNBUFFERED": "1"}
    with exclusive(work), tempfile.TemporaryDirectory(prefix=".report-run-", dir=work) as tmp:
        report_dir = Path(tmp)
        try:
            print("=== Preparação do sistema ===", flush=True)
            system_packages(args.skip_system_packages)
            common = ["--work", str(work)]
            local = [*common, "--repo", str(TOOLS.parent), "--gpu", args.gpu,
                     "--downloads", str(args.downloads), "--chunk-size", str(args.chunk_size),
                     "--min-free-gib", str(args.min_free_gib)]
            for flag, value in (("--workers", args.workers), ("--date", args.date),
                                ("--sgjp-date", args.sgjp_date)):
                if value is not None:
                    local.extend([flag, str(value)])
            tasks = [
                ("Reconstrução XML + SGJP", "run_polish_local.py", local, None, None),
                ("Relatório da base híbrida", "export_polish_diagnostics.py", common, "--output", "01-base.zip"),
                ("Motor gramatical", "run_polish_entry_grammar.py", common, "--report", "02-gramatica.zip"),
                ("Top 500", "run_polish_top500.py", common, "--report", "03-top500.zip"),
                ("Cobertura fonética", "run_polish_pronunciation_audit.py", common, "--report", "04-pronuncia.zip"),
                ("Pacote offline e armazenamento", "run_polish_storage.py",
                 common + (["--no-zstd"] if args.no_zstd else []), "--report", "05-armazenamento.zip"),
            ]
            for i, (label, script, flags, report_flag, name) in enumerate(tasks, 1):
                print(f"\n=== Etapa {i}/{len(tasks)}: {label} ===", flush=True)
                rec = {"stage": i, "name": label, "script": script, "status": "running"}
                state["stages"].append(rec)
                start = time.monotonic()
                path = report_dir/name if name else None
                # All subsequent scripts are part of the same tested, pinned environment.
                python = sys.executable if i == 1 else str(work/"venv/bin/python")
                cmd = [python, str(TOOLS/script), *flags]
                if path:
                    cmd += [report_flag, str(path)]
                try:
                    code = subprocess.run(cmd, env=env).returncode
                    rec["exit_code"] = code
                    if path and path.exists():
                        check_zip(path)
                        reports.append(path)
                    if code == 2 and script == "run_polish_storage.py" and path in reports:
                        rec["status"] = "validation_alerts"
                    elif code != 0 or (path and path not in reports):
                        raise RuntimeError(f"{script}: código {code}; relatório esperado não concluído.")
                    else:
                        rec["status"] = "completed"
                except BaseException:
                    rec["status"] = "failed"
                    raise
                finally:
                    rec["seconds"] = round(time.monotonic()-start, 2)
            state["status"] = ("review_required" if any(s["status"] == "validation_alerts" for s in state["stages"])
                               else "completed")
            code = 2 if state["status"] == "review_required" else 0
        except KeyboardInterrupt:
            state["status"] = "interrupted"
            code = 130
        except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError, zipfile.BadZipFile) as exc:
            state["status"] = "failed"
            state["error"] = str(exc)
            print(f"ERRO: {exc}", file=sys.stderr)
            code = 1
        state["finished_utc"] = datetime.now(timezone.utc).isoformat()
        if code in (1, 130):
            output = output.with_name(output.stem + "-parcial.zip")
        dst = bundle(output, reports, state)
        print(f"\nEstado: {state['status']}\nRelatório: {dst}\n"
              f"Preserve os dados de trabalho: {work}", flush=True)
        if code in (1, 130):
            print("Corrija o erro indicado e repita o mesmo comando; caches íntegros serão reaproveitados.")
        return code


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--work", type=Path, default=Path.home()/"LinguaWiki-local")
    p.add_argument("--report", type=Path, default=Path.home()/"LinguaWiki-completo-relatorio.zip")
    p.add_argument("--gpu", choices=("off", "auto"), default="auto")
    p.add_argument("--workers", type=int)
    p.add_argument("--downloads", type=int, default=3)
    p.add_argument("--chunk-size", type=int, default=400)
    p.add_argument("--date")
    p.add_argument("--sgjp-date")
    p.add_argument("--min-free-gib", type=float, default=20)
    p.add_argument("--skip-system-packages", action="store_true")
    p.add_argument("--no-zstd", action="store_true")
    a = p.parse_args(argv)
    if sys.version_info < (3, 12):
        p.error("Python 3.12 ou 3.13 necessário; LMDE 7 fornece Python 3.13.")
    if (a.workers is not None and a.workers < 1) or a.downloads < 1 or a.chunk_size < 1 or a.min_free_gib < 0:
        p.error("Quantidade de trabalhadores, downloads e fragmentos deve ser positiva; espaço não negativo.")
    try:
        return run(a)
    except (OSError, RuntimeError, ValueError, zipfile.BadZipFile) as exc:
        p.exit(1, f"ERRO: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
