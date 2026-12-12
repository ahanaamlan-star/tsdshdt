"""Component-level scaling micro-benchmarks (device counts 100..10000). Measured wall-clock on this host; NOT end-to-end runs."""
import json, os, random, sys, tempfile, time
import numpy as np
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, os.path.join(ROOT, "backend"))
from tsdshdt.config import TrustCfg
from tsdshdt.trust import TrustEngine, WindowObs
from tsdshdt.twin import DTState
from tsdshdt.checkpoint import CheckpointManager
from tsdshdt.events import make_event
from tsdshdt.ingress import Ingress
from tsdshdt.store import MemoryEventLog, SqlEventLog


def main(out=None, sizes=(100, 500, 1000, 5000, 10000), reps=3):
    out = out or os.path.join(ROOT, "RESULTS", "scaling"); os.makedirs(out, exist_ok=True); rows = []
    for n in sizes:
        zs = 8; devs = [f"d{i:05d}" for i in range(n)]; zones = {d: f"z{i // zs}" for i, d in enumerate(devs)}
        nb = {d: [e for e in devs[(i // zs) * zs:(i // zs) * zs + zs] if e != d] for i, d in enumerate(devs)}
        rng = random.Random(1); te = TrustEngine(TrustCfg(), nb); tms = []
        for k in range(reps + 1):
            obs = {}
            for d in devs:
                o = WindowObs(n=5, s_sum=5.0, rt_mean=40, err_mean=0, net_mean=0.97); o.recs = {e: [rng.random()] for e in nb[d]}; obs[d] = o
            t0 = time.perf_counter(); te.update(5.0 * (k + 1), obs); tms.append((time.perf_counter() - t0) * 1000)
        st = DTState(zones, 200, 16)
        for i, d in enumerate(devs):
            e = make_event(d, 1, 1.0, {"v": 1.0, "rt": 40, "er": 0, "nw": 0.97}); e.pos = i + 1; st.apply(e)
        cm = CheckpointManager(tempfile.mkdtemp()); m = cm.capture(st.snapshot(), 1.0); snap, rms = cm.load_valid(m)
        ing = Ingress(MemoryEventLog(), zones, TrustCfg()); evs = [make_event(devs[i % n], i // n + 1, float(i // n), {"v": 20.0, "rt": 40.0, "er": 0.0, "nw": 0.97}) for i in range(20000)]
        t0 = time.perf_counter(); [ing.accept(e, float(e.event_ts)) for e in evs]; ing_eps = len(evs) / (time.perf_counter() - t0)
        rows.append({"devices": n, "trust_update_ms": float(np.mean(tms[1:])), "trust_update_us_per_device": float(np.mean(tms[1:])) * 1000 / n, "checkpoint_bytes": m.size, "checkpoint_capture_ms": m.capture_ms,
                     "checkpoint_restore_ms": rms, "ingress_memory_eps": ing_eps})
    d = tempfile.mkdtemp(); log = SqlEventLog(os.path.join(d, "e.db")); ing = Ingress(log, {"d0": "z0"}, TrustCfg()); t0 = time.perf_counter()
    for i in range(3000): ing.accept(make_event("d0", i + 1, float(i), {"v": 20.0, "rt": 40.0, "er": 0.0, "nw": 0.97}), float(i))
    sql_eps = 3000 / (time.perf_counter() - t0)
    res = {"rows": rows, "sqlite_durable_ingest_eps": sql_eps, "note": "component micro-benchmarks on this host (single Python process); not end-to-end 10k-device runs"}
    json.dump(res, open(os.path.join(out, "scaling.json"), "w"), indent=1)
    json.dump({"suite": "scaling", "finished": True, "command": "python -m experiments.scaling", "time_model": "measured wall clock"}, open(os.path.join(out, "summary.json"), "w"), indent=1)
    print("scaling ->", out); return res


if __name__ == "__main__":
    main()
