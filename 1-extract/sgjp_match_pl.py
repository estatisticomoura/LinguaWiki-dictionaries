"""Bounded exact CPU prefilter; optional CUDA membership pilot for SGJP.

The output invariant is exact (lemma, surface) membership. CUDA may only
preselect candidates via process-local 64-bit Python hashes; every positive
is rechecked against exact strings. Hash collisions cannot add evidence.
Activate GPU only when measured matching (hashing, transfer, kernel,
transfer back, exact verification) beats CPU, including amortized setup.
"""
import json
import os
from pathlib import Path
import time

MASK=(1<<64)-1
MAX_PAIRS=2_000_000


class ExactMatcher:
    def __init__(self,db,mode=None,gpu=None,profile_path=None):
        self.mode=mode or os.environ.get("LINGUAWIKI_SGJP_MATCHER","disk")
        self.gpu=gpu or os.environ.get("LINGUAWIKI_GPU","off")
        self.path=profile_path or os.environ.get("LINGUAWIKI_ACCELERATION_REPORT")
        self.wanted=None;self.cuda=None;self.tested=False
        self.profile={"requested_matcher":self.mode,"requested_gpu":self.gpu,"selected":"disk","gpu_active":False}
        if self.mode=="auto":
            count=db.execute("SELECT count(*) FROM wanted").fetchone()[0]
            # Bound the optional RAM index by both count and available memory.
            from download_and_extract import memory_available
            mem=memory_available()
            cap=min(MAX_PAIRS,max(0,(mem-2*1024**3)//400)) if mem is not None else 300_000
            self.profile.update({"wanted_pairs":count,"ram_pair_cap":cap})
            if 0<count<=cap:
                t=time.monotonic()
                self.wanted=set(db.execute("SELECT lemma,surface FROM wanted"))
                self.profile.update({"selected":"cpu-exact","cpu_setup_seconds":round(time.monotonic()-t,5)})
        if self.gpu=="auto" and self.wanted:
            try:
                import numpy as np
                import cupy as cp
                t=time.monotonic()
                fp=np.fromiter((hash(pair)&MASK for pair in self.wanted),dtype=np.uint64,count=len(self.wanted))
                gpu_keys=cp.unique(cp.asarray(fp))
                cp.cuda.Stream.null.synchronize()
                self.cuda=(np,cp,gpu_keys)
                self.profile.update({"cuda_version":cp.__version__,"gpu_setup_seconds":round(time.monotonic()-t,5),
                                    "gpu_device":str(cp.cuda.Device().id)})
            except Exception as exc:
                self.profile["gpu_fallback"]=f"{type(exc).__name__}: {exc}"
        elif self.gpu=="auto":
            self.profile["gpu_fallback"]="Exact RAM index exceeds safe memory budget or is empty."
        self.save()

    def save(self):
        if not self.path:return
        p=Path(self.path);p.parent.mkdir(parents=True,exist_ok=True)
        t=p.with_name(p.name+".partial")
        t.write_text(json.dumps(self.profile,indent=2)+"\n");t.replace(p)

    def cpu(self,rows):
        return [r for r in rows if (r[0],r[1]) in self.wanted]

    def gpu_rows(self,rows):
        np,cp,keys=self.cuda
        fp=np.fromiter((hash((r[0],r[1]))&MASK for r in rows),dtype=np.uint64,count=len(rows))
        vals=cp.asarray(fp)
        idx=cp.searchsorted(keys,vals)
        # Clamp to avoid out-of-range reads; sentinel test rejects indices
        # beyond the upper bound. The host exact check handles collisions.
        valid=(idx<len(keys)) & (keys[cp.minimum(idx,len(keys)-1)]==vals)
        positions=cp.asnumpy(cp.flatnonzero(valid))
        return [rows[int(i)] for i in positions if (rows[int(i)][0],rows[int(i)][1]) in self.wanted]

    def match(self,rows):
        """Return exact matched rows, or None to use bounded SQLite lookup."""
        if self.wanted is None:return None
        if not self.cuda:return self.cpu(rows)
        if not self.tested:
            self.tested=True
            try:
                # First real chunk: three timed repeats; compare exact rows.
                # Warm GPU kernel once, then account setup over a conservative
                # 100 chunks rather than assuming free initialization.
                expected=self.cpu(rows)
                if self.gpu_rows(rows)!=expected:raise ValueError("CUDA parity mismatch")
                cpu_times=[];gpu_times=[]
                for _ in range(3):
                    t=time.monotonic();v=self.cpu(rows);cpu_times.append(time.monotonic()-t)
                    t=time.monotonic();g=self.gpu_rows(rows);gpu_times.append(time.monotonic()-t)
                    if g!=v:raise ValueError("CUDA parity mismatch")
                cpu=sorted(cpu_times)[1];gpu=sorted(gpu_times)[1]
                amortized=gpu+self.profile["gpu_setup_seconds"]/100
                self.profile.update({"benchmark_rows":len(rows),"cpu_seconds":cpu,"gpu_seconds":gpu,
                                     "gpu_amortized_seconds":amortized,"parity":True})
                if amortized<cpu*0.8:
                    self.profile.update({"selected":"cuda-exact-prefilter","gpu_active":True})
                else:
                    self.profile["gpu_fallback"]="No measured >=20% end-to-end improvement."
                    self.cuda=None
                self.save()
                return expected
            except Exception as exc:
                self.profile["gpu_fallback"]=f"{type(exc).__name__}: {exc}"
                self.cuda=None;self.save()
                return self.cpu(rows)
        try:
            return self.gpu_rows(rows)
        except Exception as exc:
            self.profile.update({"selected":"cpu-exact","gpu_active":False,"gpu_fallback":f"{type(exc).__name__}: {exc}"})
            self.cuda=None;self.save()
            return self.cpu(rows)


def insert_batch(db,matcher,rows):
    selected=matcher.match(rows)
    if selected is None:
        db.executemany("""INSERT INTO ref SELECT ?,?,?,?,?,? WHERE EXISTS
              (SELECT 1 FROM wanted WHERE lemma=? AND surface=?)""",
              (r+(r[0],r[1]) for r in rows))
    else:
        db.executemany("INSERT INTO ref VALUES (?,?,?,?,?,?)",selected)
