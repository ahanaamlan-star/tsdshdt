"""Anomaly-detector comparison on IDENTICAL labelled windows: transparent threshold detector vs Isolation Forest (an unsupervised
comparison model, NOT an LSTM). The LSTM comparison is reported NOT RUN (no deep-learning runtime in the build environment)."""
import json, math, os, sys, time, tracemalloc
import numpy as np
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, os.path.join(ROOT, "backend"))
from tsdshdt.anomaly import ThresholdDetector, IsolationForestDetector, container_health, prf
from tsdshdt.energy import EnergyMeter
from experiments.stats import summarize

W = 5


def trace(seed, faults=True, T=600):
    rng = np.random.default_rng(seed)
    tel = np.stack([np.clip(rng.normal(0.38, 0.03, T), 0, 1), np.clip(rng.normal(0.45, 0.02, T), 0, 1), np.clip(rng.normal(0.01, 0.005, T), 0, 1), np.clip(rng.normal(0.97, 0.01, T), 0, 1)], 1)
    y = np.zeros(T, bool); onsets = []
    if faults:
        for k, on in enumerate(sorted(rng.choice(np.arange(40, T - 60, 40), 2, replace=False))):
            res = "cpu" if k % 2 == 0 else "mem"; onsets.append(int(on))
            for j in range(26):
                f = min(1.0, j / 20.0); i = on + j
                tel[i, 0 if res == "cpu" else 1] += (0.62 if res == "cpu" else 0.55) * f; tel[i, 2] += 0.15 * f; tel[i, 3] -= 0.2 * f; y[i] = True
    return np.clip(tel, 0, 1), y, onsets


def windows(tel, y):
    n = len(tel) // W; X = np.array([tel[i * W:(i + 1) * W].mean(0) for i in range(n)]); lab = np.array([y[i * W:(i + 1) * W].any() for i in range(n)]); return X, lab


def main(seeds=30, out=None):
    out = out or os.path.join(ROOT, "RESULTS", "detector"); os.makedirs(out, exist_ok=True)
    Xtr = np.vstack([windows(*trace(100 + s, False)[:2])[0] for s in range(20)])
    rows = []
    for s in range(1, seeds + 1):
        tel, y, onsets = trace(s); X, lab = windows(tel, y)
        # threshold detector (per-second persistence), window positive if fired inside window
        det = ThresholdDetector(0.7, 2); fired = np.zeros(len(tel), bool); t0 = time.perf_counter()
        for i, r in enumerate(tel): fired[i] = det.step(*r)[0]
        thr_ms = (time.perf_counter() - t0) * 1000 / len(tel)
        pred_t = np.array([fired[i * W:(i + 1) * W].any() for i in range(len(X))])
        delays = []
        for on in onsets:
            idx = np.where(fired[on:on + 30])[0]; delays.append(float(idx[0]) if len(idx) else math.nan)
        iso = IsolationForestDetector(s).fit(Xtr); t0 = time.perf_counter(); pred_i = iso.predict(X); iso_ms = (time.perf_counter() - t0) * 1000 / len(X)
        # isolation-forest delay: first predicted window at/after onset window (x W seconds)
        di = []
        for on in onsets:
            w0 = on // W; idx = np.where(pred_i[w0:w0 + 7])[0]; di.append(float(idx[0] * W) if len(idx) else math.nan)
        for name, pred, dl, ms in (("threshold", pred_t, delays, thr_ms), ("isolation_forest", pred_i, di, iso_ms)):
            tp = int((pred & lab).sum()); fp = int((pred & ~lab).sum()); fn = int((~pred & lab).sum()); tn = int((~pred & ~lab).sum())
            p, r, f = prf(tp, fp, fn)
            rows.append({"detector": name, "seed": s, "TP": tp, "FP": fp, "FN": fn, "TN": tn, "precision": p, "recall": r, "f1": f, "fpr": fp / (fp + tn) if fp + tn else math.nan,
                         "detection_delay_s": float(np.nanmean(dl)) if len(dl) and not np.all(np.isnan(dl)) else math.nan, "cpu_ms_per_sample": ms})
    import csv
    with open(os.path.join(out, "runs.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
    agg = {}
    for d in ("threshold", "isolation_forest"):
        sub = [r for r in rows if r["detector"] == d]; agg[d] = {m: summarize([r[m] for r in sub]) for m in ("precision", "recall", "f1", "fpr", "detection_delay_s", "cpu_ms_per_sample")}
        agg[d]["pooled"] = dict(zip(("precision", "recall", "f1"), prf(sum(r["TP"] for r in sub), sum(r["FP"] for r in sub), sum(r["FN"] for r in sub))))
    # memory + energy for one pass of each
    tel, y, _ = trace(1); X, _ = windows(tel, y)
    tracemalloc.start(); em = EnergyMeter(); det = ThresholdDetector(0.7, 2); [det.step(*r) for r in tel]; thr_e = em.stop(); thr_mem = tracemalloc.get_traced_memory()[1]; tracemalloc.stop()
    tracemalloc.start(); em = EnergyMeter(); iso = IsolationForestDetector(1).fit(Xtr); iso.predict(X); iso_e = em.stop(); iso_mem = tracemalloc.get_traced_memory()[1]; tracemalloc.stop()
    agg["resources"] = {"threshold": {"peak_py_mem_KB": thr_mem / 1024, **thr_e}, "isolation_forest": {"peak_py_mem_KB": iso_mem / 1024, **iso_e, "includes_training": True}}
    agg["lstm"] = {"status": "NOT RUN", "reason": "no deep-learning runtime in the build environment; LSTMDetector raises NotAvailable. Command to run once available is documented in README ('Optional modules')."}
    agg["unit"] = f"{W}-second windows; label = window overlaps an injected CPU/memory pressure ramp; same windows for both detectors"
    json.dump(agg, open(os.path.join(out, "aggregate.json"), "w"), indent=1)
    json.dump({"suite": "detector", "seeds": seeds, "finished": True, "command": "python -m experiments.detector", "time_model": "measured CPU time on this host; energy is an ESTIMATE unless RAPL is readable"}, open(os.path.join(out, "summary.json"), "w"), indent=1)
    print("detector ->", out); return agg


if __name__ == "__main__":
    main()
