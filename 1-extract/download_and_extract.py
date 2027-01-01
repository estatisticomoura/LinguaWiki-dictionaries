#!/usr/bin/env python3
"""LinguaWiki local bootstrap (Linux, Python 3.12+; no account or API key).

Download a frozen set of original dumps, build a private Python environment,
then invoke the deterministic hybrid pipeline. Existing verified downloads
and shards are reusable. No root, no automatic publication.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import contextlib
import fcntl
import gzip
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import venv

from progress_display import monitor

BASES = (
    "https://dumps.wikimedia.org",
    "https://openbsd.c3sl.ufpr.br/wikipedia",
)
SGJP_BASE = "https://download.sgjp.pl/morfeusz/current"
SGJP_KNOWN = {"20261213": "756a395fe4ad771ad76eb2de8066010af304da15e3c85aa67003090c80af15f9"}
BROWN_SHA256 = "9b275f9b3b95d7bd66ccfb7cd259f445a13bbe5d1f4107aba09fd3e8364bafa6"
SOURCES = {
    "wikitextprocessor": ("tatuylonen/wikitextprocessor", "76598f8b5db371f2b7c87d438dc20924c3118717",
                         "9bfe5895d523834d4de0ebda20e26a126610ed08461fffd05dc99d37354a64ee"),
    "wiktextract": ("tatuylonen/wiktextract", "859b68591078534f3e7b198e80e770f53e023709",
                   "9d9d9ad7294ca630200249274a39eb3dee3ed3e36e4ba2fd5c19596fac171fae"),
    "scribunto": ("wikimedia/mediawiki-extensions-Scribunto", "d35ca1f8d5fd23f1a9915e497cc00cac238f28c4",
                  "84165d66bfa4f6234213b97b4ddaca841ba92ea61e2185caec08dbb739bc2819"),
}
# Exact original file receipts from stage 12, for reproducibility if
# status/checksum metadata for the archived date goes offline.
FROZEN_DATE = "20261201"
FROZEN = {'pl': [{'name': 'plwiktionary-20261201-pages-articles-multistream.xml.bz2',
         'sha1': '06ddd2c5f4d3bc7f036f1d67a4d97a060070d686',
         'sha256': 'd737d7773e05368a0942872790554e77d58265df3b62fcc49808628adde4f948',
         'size': 194875136}],
 'en': [{'name': 'enwiktionary-20261201-pages-articles-multistream1.xml-p1p1500000.bz2',
         'sha1': '086465ab6985aeb6408ccbdc4fb0c69423533fdd',
         'sha256': '077ea31f25310336bcd2cc1c8ee7a1e0ad52b66fd0e3113451402e6651175ed4',
         'size': 374205970},
        {'name': 'enwiktionary-20261201-pages-articles-multistream1.xml-p1500001p3000000.bz2',
         'sha1': 'd1a2108820ee16067ce1b6e564d8e9a8ac9d697c',
         'sha256': 'f24377b1115189352c9459280ebccacdc8e3b8c89a79aa917413f2e65c491e97',
         'size': 189627952},
        {'name': 'enwiktionary-20261201-pages-articles-multistream1.xml-p3000001p4500000.bz2',
         'sha1': '7f95dfddd3090adce80189f45042041b9bfc3f34',
         'sha256': 'e469aef3506c2967546e19573534907dccc309b014b6c7ea51f8f981da63a625',
         'size': 207471228},
        {'name': 'enwiktionary-20261201-pages-articles-multistream1.xml-p4500001p6000000.bz2',
         'sha1': '3ed9d8e70abb11b6bc17d4f64bce55da0939aa89',
         'sha256': '67762daaf41e7844477e708ebe4f1b3d6c6dff39ecf5e348cb8ee50e0b8ed680',
         'size': 198964500},
        {'name': 'enwiktionary-20261201-pages-articles-multistream1.xml-p6000001p7500000.bz2',
         'sha1': '45290b800bfefbc0105c491a8292ef9bea0eb717',
         'sha256': 'b94707c820658d5dd63c2a609abefa72d5274cdc31af6ace50d1ff1bf22b83df',
         'size': 230224472},
        {'name': 'enwiktionary-20261201-pages-articles-multistream1.xml-p7500001p9000000.bz2',
         'sha1': '47ba14f02c7f4bc7fbdf7095fb0f62b94dfcbf24',
         'sha256': '1108cb2d6d4a0d2adaf000181aef4f22940de9288b11e1e007f8f22ef306b5e1',
         'size': 242273058},
        {'name': 'enwiktionary-20261201-pages-articles-multistream1.xml-p9000001p10500000.bz2',
         'sha1': 'fc27ba0a76483324b69ec7247fa5a3a9b58ac7a5',
         'sha256': '0243b2993ff62676c084390aadcb3eac4b5bf57377e65a5835495391dc706210',
         'size': 309934056},
        {'name': 'enwiktionary-20261201-pages-articles-multistream1.xml-p10500001p12000000.bz2',
         'sha1': 'e74517da779f1479d7f24f64a55fdef8f8683b4f',
         'sha256': 'eabe0682f8d200c15e76209cfa651d13092d0ea0ed849a214c29029ef82dfa23',
         'size': 198261090},
        {'name': 'enwiktionary-20261201-pages-articles-multistream1.xml-p12000001p13500000.bz2',
         'sha1': 'dd38f43c9b10cc07843869f0facf13d37881c365',
         'sha256': 'ace68cb1da1225f64c6c6dcf83598b29ddb687f2b05f38d8d6ef5634a8514f63',
         'size': 64356710},
        {'name': 'enwiktionary-20261201-pages-articles-multistream1.xml-p13500001p13656721.bz2',
         'sha1': '52917e915a45cc0496be5f6a44153ba2e15fa0d0',
         'sha256': 'fd5b9b1a20e0aad84b05a5a26b918e92301384ef9b5df0dc6dfa30b545aec9d1',
         'size': 12464452}]}
# Wikimedia answers 200 questions a minute to a program that says how to reach its author, and 10 to the others.
UA = "LinguaWiki-dictionaries/1.0 (https://github.com/estatisticomoura/LinguaWiki-dictionaries) Python-urllib"
MIB = 1024**2
GIB = 1024**3


def log(message):
    print(message, flush=True)


def digest(path, algo="sha256"):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, algo).hexdigest()


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path, value):
    path = Path(path)
    tmp = path.with_name(path.name + ".partial")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


@contextlib.contextmanager
def lock(root):
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".run.lock").open("a+") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as e:
            raise RuntimeError("Another LinguaWiki run is using this work directory.") from e
        yield


def request(url, headers=None, timeout=60):
    if not url.startswith("https://") and not url.startswith("http://127.0.0.1:"):
        raise ValueError("Only HTTPS source URLs (or local test server) are allowed")
    response = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA, **(headers or {})}), timeout=timeout)
    if url.startswith("https://") and not response.geturl().startswith("https://"):
        response.close()
        raise ValueError("Insecure redirect rejected")
    return response


def fetch_bytes(url, limit=20*MIB):
    with request(url) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"Metadata exceeds limit: {url}")
    return data


def download(urls, target, *, expected=None, algo="sha256", size=None, validator=None, attempts=3):
    """Resume a managed .part; only atomically publish a verified complete file."""
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")

    def check(path):
        if size is not None and path.stat().st_size != size:
            raise ValueError(f"Wrong size: {path.name}")
        if expected is not None and digest(path, algo) != expected:
            raise ValueError(f"{algo} mismatch: {path.name}")
        if validator:
            validator(path)

    if target.exists():
        check(target)  # Do not silently overwrite a user's existing file.
        log(f"Verified cache: {target.name}")
        return target
    if part.exists() and ((size is not None and part.stat().st_size == size) or (size is None and (expected or validator))):
        try:
            check(part)
            part.replace(target)
            log(f"Verified completed partial: {target.name}")
            return target
        except (ValueError, OSError, EOFError):
            if size is not None and part.stat().st_size == size:
                part.unlink()
    errors = []
    for attempt in range(attempts):
        for url in urls:
            try:
                offset = part.stat().st_size if part.exists() else 0
                if size is not None and offset > size:
                    part.unlink()
                    offset = 0
                headers = {"Range": f"bytes={offset}-"} if offset else {}
                with request(url, headers) as response:
                    status = getattr(response, "status", 200)
                    if status == 206:
                        value = response.headers.get("Content-Range", "")
                        match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+|\*)", value)
                        if not offset or not match or int(match[1]) != offset:
                            raise ValueError("Invalid Content-Range")
                        if size is not None and match[3] != "*" and int(match[3]) != size:
                            raise ValueError("Range total size mismatch")
                    elif status == 200:
                        offset = 0  # server ignored Range: restart, never append.
                    else:
                        raise ValueError(f"Unexpected HTTP status {status}")
                    length = response.headers.get("Content-Length")
                    total = offset + int(length) if length is not None else size
                    start = time.monotonic()
                    last = start
                    written = offset
                    with part.open("ab" if offset else "wb") as out:
                        while block := response.read(MIB):
                            out.write(block)
                            written += len(block)
                            now = time.monotonic()
                            if now - last >= 10:
                                pct = f" ({100*written/total:.1f}%)" if total else ""
                                log(f"  {target.name}: {written/MIB:.1f} MiB{pct}")
                                last = now
                    if total is not None and written != total:
                        raise OSError(f"Incomplete transfer ({written}/{total})")
                try:
                    check(part)
                except (ValueError, OSError, EOFError):
                    part.unlink(missing_ok=True)  # only script-owned incomplete file
                    raise
                part.replace(target)
                log(f"Downloaded and verified: {target.name} ({target.stat().st_size/MIB:.1f} MiB)")
                return target
            except (OSError, ValueError, EOFError, urllib.error.URLError, http.client.HTTPException) as e:
                errors.append(f"{url}: {e}")
                log(f"Download retry: {e}")
        if attempt + 1 < attempts:
            time.sleep(2**attempt)
    raise RuntimeError("Download failed; rerun to resume.\n" + "\n".join(errors[-len(urls):]))


def list_dates(edition, bases=BASES):
    for base in bases:
        try:
            page = fetch_bytes(f"{base}/{edition}wiktionary/").decode("utf-8", errors="replace")
            dates = set(re.findall(r'href=["\'](?:[^"\']*/)?(\d{8})/["\']', page))
            if dates:
                return dates
        except (OSError, ValueError):
            continue
    raise RuntimeError(f"Cannot discover dated dumps for {edition}")


def parse_sha1s(data, edition, date):
    result = {}
    prefix = f"{edition}wiktionary-{date}-pages-articles-multistream"
    relevant = re.compile(re.escape(prefix) + (r"\.xml\.bz2" if edition!="en" else r"\d+\.xml-p\d+p\d+\.bz2"))
    for line in data.decode("utf-8").splitlines():
        match = re.fullmatch(r"([0-9a-fA-F]{40})\s+\*?([^ /\\]+)", line.strip())
        if match:
            sha, name = match.groups()
            if not relevant.fullmatch(name):
                continue
            if name in result and result[name] != sha.lower():
                raise ValueError("Conflicting published checksums")
            result[name] = sha.lower()
    if edition != "en":
        name = prefix + ".xml.bz2"
        if name not in result:
            raise ValueError("Complete articles dump not in checksum file")
        return [{"name": name, "sha1": result[name]}]
    pattern = re.compile(re.escape(prefix) + r"\d+\.xml-p(\d+)p(\d+)\.bz2")
    parts = []
    for name, sha in result.items():
        match = pattern.fullmatch(name)
        if match:
            parts.append((int(match[1]), int(match[2]), name, sha))
    parts.sort()
    if not parts or parts[0][0] != 1 or any(x[0] > x[1] for x in parts) or any(y[0] != x[1] + 1 for x, y in zip(parts, parts[1:])):
        raise ValueError("English split XML parts absent, overlapping or non-contiguous")
    return [{"name": name, "sha1": sha} for _, _, name, sha in parts]


def plan_edition(edition, date, bases=BASES):
    """Require a completed dump job and a published SHA1 for each original."""
    errors = []
    unavailable = 0
    wiki = edition + "wiktionary"
    checksum_name = f"{wiki}-{date}-sha1sums.txt"
    for base in bases:
        url = f"{base}/{wiki}/{date}"
        try:
            checksums = fetch_bytes(f"{url}/{checksum_name}")
            files = parse_sha1s(checksums, edition, date)
            status = json.loads(fetch_bytes(f"{url}/dumpstatus.json"))
            published = {}
            candidates = set()
            for job in status["jobs"].values():
                for name, info in job.get("files", {}).items():
                    if job.get("status") == "done":
                        published[name] = info
                    if re.fullmatch(re.escape(f"{wiki}-{date}-pages-articles-multistream") + (r"\.xml\.bz2" if edition!="en" else r"\d+\.xml-p\d+p\d+\.bz2"), name):
                        candidates.add(name)
            wanted = {v["name"] for v in files}
            if wanted != candidates or not wanted <= published.keys():
                raise ValueError("The complete original articles job is not marked done")
            for f in files:
                info = published[f["name"]]
                f["size"] = int(info["size"])
                if f["size"] <= 0 or info.get("sha1") and info["sha1"].lower() != f["sha1"]:
                    raise ValueError("Dump status size/checksum conflict")
                # Start with the verified metadata mirror; fallback to the other.
                f["urls"] = [f"{b}/{wiki}/{date}/{f['name']}" for b in (base, *[m for m in bases if m != base])]
            if date==FROZEN_DATE and edition in FROZEN:
                known={x["name"]:x for x in FROZEN[edition]}
                if set(known)!=wanted:raise ValueError("Frozen source file set changed")
                for f in files:
                    if any(f[k]!=known[f["name"]][k] for k in ("sha1","size")):
                        raise ValueError("Frozen source receipt mismatch")
                    f["sha256"]=known[f["name"]]["sha256"]
            return {"edition": edition, "date": date, "files": files, "checksum_file": checksum_name,
                    "checksum_sha256": hashlib.sha256(checksums).hexdigest(), "metadata_base": url}, checksums
        except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException) as e:
            if isinstance(e,(OSError,http.client.HTTPException)):
                unavailable += 1
            errors.append(f"{url}: {e}")
    if date == FROZEN_DATE and edition in FROZEN and tuple(bases) == BASES:
        # Only reuse known exact inputs if metadata cannot be retrieved.
        # An explicit inconsistency or changed dump must still be rejected.
        if unavailable == len(bases):
            files = [dict(x, urls=[f"{b}/{wiki}/{date}/{x['name']}" for b in bases])
                     for x in FROZEN[edition]]
            checksums = "".join(f"{x['sha1']}  {x['name']}\n" for x in files).encode()
            log(f"Using verified stage-12 receipts for {edition}, {date}.")
            return {"edition":edition, "date":date, "files":files,
                    "checksum_file":f"{wiki}-{date}-selected-sha1sums.txt",
                    "checksum_sha256":hashlib.sha256(checksums).hexdigest(),
                    "metadata_base":"Archived stage-12 input receipts"}, checksums
    raise RuntimeError("No completed verified dump found: " + "; ".join(errors))



def choose_sgjp(date):
    if date is None or date == "latest":
        page = fetch_bytes(SGJP_BASE + "/").decode("utf-8", errors="replace")
        dates = sorted(set(re.findall(r"sgjp-(\d{8})\.tab\.gz", page)), reverse=True)
        if not dates:
            raise RuntimeError("SGJP tabular dictionary not listed")
        date = dates[0]
    if not re.fullmatch(r"\d{8}", date):
        raise ValueError("SGJP date must be YYYYMMDD")
    name = f"sgjp-{date}.tab.gz"
    return {"date": date, "name": name, "url": f"{SGJP_BASE}/{name}", "known_sha256": SGJP_KNOWN.get(date)}


def resolve_plan(root, date=None, sg_date=None):
    marker = root / "source-plan.json"
    if marker.exists():
        plan = read_json(marker)
        if date not in (None, "latest", plan["date"]) or sg_date not in (None, "latest", plan["sgjp"]["date"]):
            raise ValueError("This work directory has a frozen snapshot. Choose a new --work for an update.")
        for ed in ("pl","en"):
            f = root/"downloads"/ed/plan[ed]["checksum_file"]
            if digest(f) != plan[ed]["checksum_sha256"]:
                raise ValueError("Frozen source checksum list changed")
            parsed = parse_sha1s(f.read_bytes(), ed, plan["date"])
            if parsed != [{k:x[k] for k in ("name","sha1")} for x in plan[ed]["files"]]:
                raise ValueError("Frozen file list mismatch")
        return plan
    if date is None or date == "latest":
        try:
            dates = sorted(list_dates("pl") & list_dates("en"), reverse=True)
        except RuntimeError:
            log(f"Live date indexes unavailable; trying the exact archived {FROZEN_DATE} snapshot.")
            dates=[FROZEN_DATE]
    else:
        if not re.fullmatch(r"\d{8}", date):
            raise ValueError("--date must be YYYYMMDD or latest")
        dates = [date]
    if not dates:
        raise RuntimeError("No common dated Wiktionary run")
    last_error = None
    for candidate in dates:
        try:
            pl, pl_sum = plan_edition("pl",candidate)
            en, en_sum = plan_edition("en",candidate)
            sg = choose_sgjp(sg_date)
            break
        except RuntimeError as e:
            last_error = e
            log(f"Snapshot {candidate} not usable: {e}")
    else:
        raise RuntimeError(f"No complete common snapshot: {last_error}")
    plan = {"schema":"linguawiki.local-source-plan.v1","date":candidate,"pl":pl,"en":en,"sgjp":sg}
    for ed, checksums in (("pl",pl_sum),("en",en_sum)):
        dest = root/"downloads"/ed/plan[ed]["checksum_file"]
        dest.parent.mkdir(parents=True,exist_ok=True)
        dest.write_bytes(checksums)
    write_json(marker,plan)
    return plan


def validate_sgjp(path):
    with gzip.open(path,"rb") as f:
        if not f.readline().startswith(b"#!DICT-ID pl.sgjp."):
            raise ValueError("Invalid SGJP dictionary header")
        # Read the entire stream once, including trailer CRC, not just header.
        while f.read(8*MIB):
            pass


def download_data(root,plan,parallel):
    jobs=[]
    for ed in ("pl","en"):
        for spec in plan[ed]["files"]:
            jobs.append((spec["urls"], root/"downloads"/ed/spec["name"], spec["sha1"],spec["size"],spec.get("sha256")))
    pending=sum(size for _,path,_,size,_ in jobs if not path.exists())
    if shutil.disk_usage(root).free < pending + 128*MIB:
        raise OSError("Not enough free disk space for remaining original downloads")
    def get(job):
        urls,path,sha,size,sha256=job
        def verify_strong(p):
            if sha256 and digest(p)!=sha256:raise ValueError("Frozen SHA-256 mismatch")
        return download(urls,path,expected=sha,algo="sha1",size=size,validator=verify_strong)
    with concurrent.futures.ThreadPoolExecutor(max_workers=parallel) as ex:
        list(ex.map(get,jobs))
    sg=plan["sgjp"]
    path=root/"downloads"/"sgjp"/sg["name"]
    receipt=path.with_name(path.name+".sha256.json")
    expected=sg["known_sha256"]
    if receipt.exists():
        cached=read_json(receipt)
        if cached["url"]!=sg["url"] or expected and cached["sha256"]!=expected:
            raise ValueError("SGJP source identity changed")
        expected=cached["sha256"]
    download([sg["url"]],path,expected=expected,validator=validate_sgjp)
    write_json(receipt,{"url":sg["url"],"sha256":digest(path),"size":path.stat().st_size,
                        "known_reference_checksum":bool(sg["known_sha256"])})
    # Store a SHA-256 provenance record for every source, in addition to the
    # published Wikimedia SHA-1 checked by the downloader.
    write_json(root/"source-files.json",{"files":[{"path":str(p.relative_to(root)),"sha1":sha,"sha256":digest(p),"size":size} for _,p,sha,size,_ in jobs],
        "sgjp":{"path":str(path.relative_to(root)),**read_json(receipt)}})
    return path


def cpu_budget():
    n = len(os.sched_getaffinity(0)) if hasattr(os,"sched_getaffinity") else (os.cpu_count() or 1)
    try:
        q,period=Path("/sys/fs/cgroup/cpu.max").read_text().split()
        if q!="max":
            n=min(n,max(1,int(q)//int(period)))
    except (OSError,ValueError):
        pass
    return max(1,n)


def memory_available():
    values=[]
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                values.append(int(line.split()[1])*1024)
                break
    except (OSError,ValueError):
        pass
    try:
        limit=Path("/sys/fs/cgroup/memory.max").read_text().strip()
        if limit!="max":
            values.append(max(0,int(limit)-int(Path("/sys/fs/cgroup/memory.current").read_text())))
    except (OSError,ValueError):
        pass
    return min(values) if values else None


def choose_workers(explicit=None):
    cpus=cpu_budget()
    mem=memory_available()
    # Conservative starting budget per independent Lua/XML process;
    # workers observed in real dumps vary with entry complexity.
    ram_cap=max(1,int((mem-3*GIB)/(1.25*GIB))) if mem is not None else cpus
    return (explicit if explicit is not None else min(cpus,ram_cap)),cpus,mem


def nvidia_status():
    try:
        out=subprocess.run(["nvidia-smi","--query-gpu=name,driver_version,memory.total",
                            "--format=csv,noheader,nounits"],capture_output=True,text=True,check=True,timeout=15)
        return out.stdout.strip()
    except (OSError,subprocess.SubprocessError):
        return None


def get_repo(root,explicit=None,repo_url=None):
    if explicit:
        repo=Path(explicit).expanduser().resolve()
    else:
        repo=Path(__file__).resolve().parent.parent
        if not (repo/"1-extract"/"dumps_to_staging.py").is_file():
            repo=root/"engine"
            if not repo.exists():
                subprocess.run(["git","clone",repo_url or "https://github.com/estatisticomoura/LinguaWiki-dictionaries.git",str(repo)],check=True)
    if not (repo/"1-extract"/"dumps_to_staging.py").is_file():
        raise FileNotFoundError("Pipeline files not found; use --repo PATH with a checkout of LinguaWiki-dictionaries.")
    if not (repo/"1-extract"/"data"/"local-requirements.txt").is_file():
        raise FileNotFoundError("Local runner dependencies not found; update the checkout.")
    return repo


def unpack_source(archive,dest,top):
    if dest.exists():
        shutil.rmtree(dest)  # script-owned build directory, never a source checkout
    with tempfile.TemporaryDirectory(prefix=".unpack-",dir=dest.parent) as tmp:
        with tarfile.open(archive,"r:gz") as tar:
            tar.extractall(tmp,filter="data")
        folder=Path(tmp)/top
        if not folder.is_dir():
            raise ValueError("Unexpected archive root")
        folder.rename(dest)


def run_cmd(cmd,log_path=None,hide_shards=False,panel=False,**kwargs):
    cmd=list(map(str,cmd))
    if not panel:log("+ "+" ".join(cmd if "-c" not in cmd else cmd[:2]+["<environment check>"]))
    # Own process group, including worker children; Ctrl-C/SIGTERM does
    # not leave background extractors writing the same work directory.
    popen_args={"start_new_session":True,**kwargs}
    if log_path is not None:
        popen_args.update(stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,bufsize=1)
    with subprocess.Popen(cmd,**popen_args) as child:
        try:
            if log_path is not None:
                with Path(log_path).open("a",encoding="utf-8",buffering=1) as out:
                    out.write("\n+ "+" ".join(cmd)+"\n")
                    for line in child.stdout:
                        if not panel and not (hide_shards and re.fullmatch(r"Shard \d+: \d+ pages, \d+ records\s*",line)):
                            print(line,end="",flush=True)
                        out.write(line)
            rc=child.wait()
            if rc and panel:raise RuntimeError(f"Processo encerrado com código {rc}. Consulte {log_path}")
            if rc:raise subprocess.CalledProcessError(rc,cmd)
        except KeyboardInterrupt:
            for sig,seconds in ((signal.SIGINT,15),(signal.SIGTERM,10),(signal.SIGKILL,5)):
                try:os.killpg(child.pid,sig)
                except ProcessLookupError:break
                try:child.wait(timeout=seconds);break
                except subprocess.TimeoutExpired:continue
            raise


def validate_environment(python):
    code = """from importlib.metadata import version
from importlib.resources import files
import lxml, lupa, nltk, pydantic, requests
from wikitextprocessor import Wtp
from wiktextract.config import WiktionaryConfig
assert version('wikitextprocessor') == '0.4.96'
assert version('wiktextract') == '1.99.7'
x=files('wikitextprocessor') / 'lua' / 'mediawiki-extensions-Scribunto' / 'includes' / 'Engines' / 'LuaCommon' / 'lualib' / 'mw.lua'
assert x.is_file(), x
print('Extractor and Scribunto imports OK')"""
    run_cmd([python,"-c",code])
    run_cmd([python,"-m","pip","check"])


def validate_lock(python,lockfile):
    check = """import sys
from importlib.metadata import version
from pathlib import Path
for line in Path(sys.argv[1]).read_text().splitlines():
    if not line.strip(): continue
    name,wanted=line.split('==',1)
    actual=version(name)
    if actual!=wanted: raise RuntimeError(f'{name}: expected {wanted}, got {actual}')
"""
    run_cmd([python,"-c",check,lockfile])


def _private_nltk_path(path, *, directory=False):
    """Restrict only managed paths. Never chmod through links or across accounts."""
    if directory:
        path.mkdir(mode=0o700, exist_ok=True)
    try:
        info = path.lstat()
    except FileNotFoundError:
        if directory:
            raise
        return
    valid = stat.S_ISDIR(info.st_mode) if directory else (
        stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    )
    if not valid or info.st_uid != os.geteuid():
        raise PermissionError(f"Expected an unlinked NLTK path owned by the current user: {path}")
    mode = 0o700 if directory else 0o600
    if stat.S_IMODE(info.st_mode) != mode:
        path.chmod(mode)


def prepare_brown(env,python):
    # Wiktextract's English parser otherwise calls nltk.download("brown")
    # while importing in every worker. Finish and check it before spawning.
    data = env / "nltk_data"
    target = data / "corpora" / "brown.zip"
    # A permissive umask (e.g. 0002) leaves both directories and the ZIP
    # group-writable. Fix existing caches as well as new installations.
    _private_nltk_path(data, directory=True)
    _private_nltk_path(target.parent, directory=True)
    _private_nltk_path(target)
    if not target.exists():
        _private_nltk_path(target.with_suffix(".zip.part"))
    download(["https://raw.githubusercontent.com/nltk/nltk_data/gh-pages/packages/corpora/brown.zip"],
             target,expected=BROWN_SHA256)
    _private_nltk_path(target)
    # Do not let a second corpus in ~/nltk_data mask a broken installation.
    check = ("import nltk, os; nltk.data.path[:] = [os.environ['NLTK_DATA']]; "
             "from nltk.corpus import brown; next(iter(brown.words()))")
    run_cmd([python,"-c",check],env=dict(os.environ,NLTK_DATA=str(data)))
    log("NLTK Brown corpus verified and readable.")


def install_environment(root,repo,gpu):
    cache=root/"dependency-cache";cache.mkdir(exist_ok=True)
    env=root/"venv";python=env/"bin"/"python"
    lockfile=repo/"1-extract"/"data"/"local-requirements.txt"
    identity={"python":f"{sys.version_info.major}.{sys.version_info.minor}",
              "requirements_sha256":digest(lockfile),"sources":{k:list(v) for k,v in SOURCES.items()}}
    marker=env/"linguawiki-environment.json"
    if marker.exists():
        if read_json(marker)!=identity:
            raise ValueError("Pinned environment changed; use a new --work rather than modifying a completed build.")
        validate_environment(python)
    else:
        if not python.exists() or not (env/"bin"/"pip").exists():
            try:
                venv.EnvBuilder(with_pip=True).create(env)
            except Exception as e:
                raise RuntimeError("Could not create venv. Debian/LMDE: install python3-venv, then rerun.") from e
        archives={}
        builds=cache/"source-build";builds.mkdir(exist_ok=True)
        for key,(repository,revision,sha) in SOURCES.items():
            arch=cache/f"{key}-{revision}.tar.gz"
            download([f"https://codeload.github.com/{repository}/tar.gz/{revision}"],arch,expected=sha)
            archives[key]=arch
            unpack_source(arch,builds/key,repository.split("/")[-1]+"-"+revision)
        sub=builds/"wikitextprocessor"/"src"/"wikitextprocessor"/"lua"/"mediawiki-extensions-Scribunto"
        if sub.exists():
            shutil.rmtree(sub)
        (builds/"scribunto").rename(sub)
        pip=[python,"-m","pip","--disable-pip-version-check"]
        run_cmd([*pip,"install","-r",lockfile])
        # Avoid upstream's unpinned git dependency; all source packages are pinned.
        run_cmd([*pip,"install","--no-deps","--no-build-isolation",builds/"wikitextprocessor",builds/"wiktextract"])
        validate_environment(python)
        write_json(marker,identity)
    validate_lock(python,lockfile)
    prepare_brown(env,python)
    gpu_info=nvidia_status()
    if gpu=="auto" and gpu_info:
        log(f"NVIDIA detected: {gpu_info}")
        # Optional and isolated in this venv. CPU remains fully functional.
        try:
            run_cmd([python,"-c","import cupy; assert cupy.cuda.runtime.getDeviceCount() > 0"])
        except subprocess.CalledProcessError:
            try:
                run_cmd([python,"-m","pip","--disable-pip-version-check","install","cupy-cuda12x[ctk]>=14,<15"])
                run_cmd([python,"-c","import cupy; assert cupy.cuda.runtime.getDeviceCount() > 0"])
            except subprocess.CalledProcessError:
                log("CUDA environment unavailable; using CPU fallback.")
                gpu="off"
    elif gpu=="auto":
        log("No accessible NVIDIA driver; using CPU fallback.")
        gpu="off"
    validate_lock(python,lockfile)
    with (root/"installed-packages.txt").open("w",encoding="utf-8") as out:
        subprocess.run([str(python),"-m","pip","freeze","--all"],check=True,stdout=out)
    return python,gpu,gpu_info


def main(argv=None):
    started=time.monotonic()
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--work",type=Path,default=Path.home()/"LinguaWiki-local",help="Dedicated data and environment directory")
    p.add_argument("--repo",type=Path,help="Existing checkout of this repository; autodetected when run from this folder")
    p.add_argument("--repo-url",help="Only used when the standalone script needs to clone the experimental branch")
    p.add_argument("--date",help="Wiktionary YYYYMMDD, or latest (default; frozen after first run)")
    p.add_argument("--sgjp-date",help="SGJP YYYYMMDD, or latest (default)")
    p.add_argument("--workers",type=int,help="Override automatic CPU/RAM budget")
    p.add_argument("--downloads",type=int,default=3,help="Simultaneous original-file downloads")
    p.add_argument("--chunk-size",type=int,default=400)
    p.add_argument("--gpu",choices=("off","auto"),default="off",help="Opt-in CUDA benchmark/fallback for SGJP join; extraction stays on CPU")
    p.add_argument("--downloads-only",action="store_true")
    p.add_argument("--prepare-only",action="store_true")
    p.add_argument("--min-free-gib",type=float,default=12,help="Safety threshold before a fresh processing run")
    a=p.parse_args(argv)
    if sys.version_info<(3,12):
        p.error("Python 3.12 or newer is required (Python 3.12/3.13 recommended).")
    if (a.workers is not None and a.workers<1) or a.downloads<1 or a.chunk_size<1 or a.min_free_gib<0:
        p.error("Positive worker/download/shard counts and nonnegative disk threshold required")
    root=a.work.expanduser().resolve()
    with lock(root):
        workers,cpus,mem=choose_workers(a.workers)
        log(f"CPU: {cpus} available logical CPUs; {workers} extraction workers; RAM available: {mem/GIB:.1f} GiB" if mem is not None else f"CPU: {cpus}; workers: {workers}")
        free=shutil.disk_usage(root).free/GIB
        log(f"Free disk: {free:.1f} GiB. Recommended for fresh complete run: 20+ GiB.")
        threshold=min(a.min_free_gib,4) if (root/"processing").exists() else a.min_free_gib
        if not a.downloads_only and free<threshold:
            raise OSError(f"Free disk below {threshold:g} GiB safety threshold. Choose another --work or adjust --min-free-gib.")
        plan=resolve_plan(root,a.date,a.sgjp_date)
        log(f"Frozen XML snapshot: {plan['date']}; SGJP: {plan['sgjp']['date']}; {len(plan['en']['files'])} English parts")
        log("Etapa: download e verificação das fontes.")
        sg=download_data(root,plan,a.downloads)
        if a.downloads_only:
            log("Original sources verified. Repeat without --downloads-only to process.")
            return 0
        repo=get_repo(root,a.repo,a.repo_url)
        log("Etapa: preparação do ambiente Python e teste opcional de CUDA.")
        python,gpu,gpu_info=install_environment(root,repo,a.gpu)
        write_json(root/"hardware.json",{"logical_cpus":cpus,"workers":workers,"available_ram_bytes":mem,
                   "gpu_requested":a.gpu,"nvidia_smi":gpu_info,"gpu_mode":gpu})
        env=os.environ.copy()
        env.update({"PYTHONUNBUFFERED":"1","NLTK_DATA":str(root/"venv"/"nltk_data"),"LINGUAWIKI_SGJP_MATCHER":"auto",
                    "LINGUAWIKI_GPU":gpu,"LINGUAWIKI_ACCELERATION_REPORT":str(root/"acceleration.json"),
                    "OMP_NUM_THREADS":"1","OPENBLAS_NUM_THREADS":"1","MKL_NUM_THREADS":"1"})
        cmd=[python,repo/"1-extract"/"dumps_to_staging.py",
             root/"downloads"/"pl"/plan["pl"]["files"][0]["name"],plan["pl"]["files"][0]["sha1"],
             root/"downloads"/"en",root/"downloads"/"en"/plan["en"]["checksum_file"],
             sg,root/"processing","--workers",str(workers),"--chunk-size",str(a.chunk_size)]
        if a.prepare_only:cmd.append("--prepare-only")
        env["LINGUAWIKI_PROGRESS_FILE"]=str(root/"progress.txt")
        with monitor(root,a.chunk_size,started=started) as panel:
            run_cmd(cmd,env=env,log_path=root/"processing.log",hide_shards=True,panel=panel.tty)
        if a.prepare_only:
            log(f"Sources prepared in {root/'processing'}. Repeat without --prepare-only to extract.")
        else:
            log(f"Completed requested stages. Experimental outputs: {root/'processing'/'hybrid-generations'}")
        log("No release uploaded. Inspect diagnostics and checkpoint before publishing.")
    return 0


if __name__=="__main__":
    def stop(signum,frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM,stop)
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\nInterrupted. Rerun the same command; verified downloads and completed shards are retained.",file=sys.stderr)
        raise SystemExit(130)
    except (RuntimeError,ValueError,OSError,subprocess.CalledProcessError) as exc:
        print(f"ERROR: {exc}",file=sys.stderr)
        raise SystemExit(1)
