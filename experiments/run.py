"""Reproducible experiment runner.  python -m experiments.run --suite ablation --seeds 30 --out RESULTS/ablation
Every number written to RESULTS/ is produced by executing backend code in this process tree; nothing is hard-coded."""
from __future__ import annotations
import argparse, csv, datetime, json, multiprocessing as mp, os, platform, shutil, sys, time
import numpy as np
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "backend")); sys.path.insert(0, ROOT)
from tsdshdt.config import load_config, to_dict, FEATURES, DESCRIPTIONS
from tsdshdt.sim import run_one
from experiments.stats import summarize, paired, holm

CONFIGS = ["A0", "A1", "A2", "A3", "A4", "A5"]
METRICS = ["mttd_s", "mttr_s", "availability", "downtime_s", "benign_loss_rate", "contamination_rate", "zone_mean_mae", "replay_success_rate",
           "trust_precision", "trust_recall", "trust_f1", "false_quarantine_rate", "trust_detection_delay_s", "ckpt_size_mean_B", "ckpt_capture_ms_mean",
           "ckpt_overhead_ratio", "ckpt_storage_MB_per_hr", "restore_ms_mean", "trust_update_ms_mean", "energy_J", "n_outages", "replay_expired_retention",
           "partition_overflow_lost", "never_persisted_benign", "benign_lost_after_persist", "replay_unrecoverable_gaps", "ckpt_age_at_failure_s"]
ATTACKS = [("none", {}), ("single", {}), ("collusion", {}), ("badmouth", {}), ("onoff", {}), ("highcompromised", {}), ("replay", {}),
           ("poison_6sigma", {"attack": "poison", "attack_intensity": 6.0}), ("poison_2.5sigma", {"attack": "poison", "attack_intensity": 2.5})]


def suites(args):
    S = {}
    base = {"scenario": "mixed", "attack": "collusion"}
    S["ablation"] = [("mixed+collusion", {"sim": base}, CONFIGS)]
    # isolates the restart/retry/escalation policy from probe cadence: ALL configs use the fast health probes
    S["ablation_equal_detection"] = [("mixed+collusion,equal-probes", {"sim": base, "cost": {"liveness_period_s": 2.0, "liveness_threshold": 2}}, CONFIGS)]
    S["ablation_noattack"] = [("mixed", {"sim": {"scenario": "mixed", "attack": "none"}}, CONFIGS)]
    S["attacks"] = [(n, {"sim": {"scenario": "crash_only", **({"attack": n} if not ov else ov)}}, ["A2", "A3"]) for n, ov in ATTACKS]
    S["ckpt_interval"] = [(f"tau={t}", {"sim": {"scenario": "crash_only", "attack": "none", "tau_chk_s": float(t)}}, ["A1", "A2"]) for t in (10, 20, 30, 60, 120)]
    S["retention"] = [(f"retention={r}", {"sim": {"scenario": "long_outage", "attack": "none", "retention_s": float(r), "duration_s": 700.0}}, ["A2", "A5"]) for r in (60, 120, 300, 600)]
    S["partition"] = [(f"buffer={b}", {"sim": {"scenario": "partition_crash", "attack": "none", "publisher_buffer_events": b}}, ["A2", "A5"]) for b in (10, 40, 100)]
    S["event_rate"] = [(f"rate={r}Hz", {"sim": {"scenario": "mixed", "attack": "none", "rate_hz": float(r)}}, ["A0", "A2", "A5"]) for r in (0.5, 1, 2, 4)]
    S["density"] = [(f"zone_size={z}", {"sim": {"scenario": "none", "attack": "collusion", "zone_size": z}}, ["A5"]) for z in (4, 8, 16, 32)]
    S["devices"] = [(f"devices={n}", {"sim": {"scenario": "crash_only", "attack": "none", "n_devices": n, "duration_s": 120.0}}, ["A2", "A5"]) for n in (100, 500)]
    S["replay_constrained"] = [(f"replay_eps={e}_ttl={t}", {"sim": {"scenario": "crash_only", "attack": "collusion", "event_ttl_s": float(t)}, "cost": {"replay_eps": float(e)}}, ["A2", "A3"]) for e, t in ((1500, 600), (60, 60), (40, 40))]
    S["trust_weights"] = [(f"omega={o}", {"sim": {"scenario": "none", "attack": a}, "trust": {"omega": o}}, ["A5"]) for o in ((0.5, 0.25, 0.25), (0.34, 0.33, 0.33), (0.7, 0.15, 0.15), (0.3, 0.5, 0.2)) for a in ("collusion", "onoff", "badmouth")]
    return S


def _task(t):
    cell, overrides, name, seed, cfg_path = t
    cfg = load_config(cfg_path, overrides)
    r = run_one(cfg, seed, name)
    r["cell"] = cell; return r


def write_csv(path, rows, fields=None):
    if not rows: return
    fields = fields or sorted({k for r in rows for k in r})
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore"); w.writeheader(); w.writerows(rows)


def run_suite(name, cells, seeds, out, cfg_path, seed0=1, procs=2):
    os.makedirs(out, exist_ok=True)
    tasks = [(cell, ov, cfgname, seed0 + s, cfg_path) for cell, ov, cfgs in cells for cfgname in cfgs for s in range(seeds)]
    rows, t0 = [], time.time()
    with mp.get_context("fork").Pool(procs) as pool:
        for i, r in enumerate(pool.imap_unordered(_task, tasks, chunksize=2)):
            rows.append(r)
            if i % 10 == 0:
                json.dump({"done": i + 1, "total": len(tasks), "elapsed_s": time.time() - t0}, open(os.path.join(out, "progress.json"), "w"))
    json.dump({"done": len(tasks), "total": len(tasks), "elapsed_s": time.time() - t0, "finished": True}, open(os.path.join(out, "progress.json"), "w"))
    rows.sort(key=lambda r: (r["cell"], r["config"], r["seed"]))
    return rows, time.time() - t0


def aggregate(rows, out):
    agg, cells = [], sorted({r["cell"] for r in rows})
    for cell in cells:
        for cfg in sorted({r["config"] for r in rows if r["cell"] == cell}):
            sub = [r for r in rows if r["cell"] == cell and r["config"] == cfg]
            for m in METRICS:
                s = summarize([r.get(m, np.nan) for r in sub]); agg.append({"cell": cell, "config": cfg, "metric": m, **s})
    write_csv(os.path.join(out, "aggregate.csv"), agg, ["cell", "config", "metric", "n", "mean", "sd", "median", "ci95_lo", "ci95_hi"])
    # paired comparisons: each config vs A0 baseline and vs previous rung (adjacent ablation), same seeds
    tests = []
    key = lambda r: (r["cell"], r["config"], r["seed"])
    idx = {key(r): r for r in rows}
    for cell in cells:
        cfgs = sorted({r["config"] for r in rows if r["cell"] == cell}); seeds = sorted({r["seed"] for r in rows if r["cell"] == cell})
        pairs = [(c, cfgs[0], "vs_first") for c in cfgs[1:]] + [(cfgs[i], cfgs[i - 1], "vs_previous") for i in range(2, len(cfgs))]
        for a, b, kind in pairs:
            for m in ["mttr_s", "availability", "benign_loss_rate", "contamination_rate", "zone_mean_mae", "replay_success_rate", "mttd_s"]:
                va = [idx[(cell, a, s)].get(m, np.nan) for s in seeds if (cell, a, s) in idx]; vb = [idx[(cell, b, s)].get(m, np.nan) for s in seeds if (cell, b, s) in idx]
                p = paired(va, vb); tests.append({"cell": cell, "comparison": f"{a} - {b}", "kind": kind, "metric": m, **p})
    adj = holm([t["p"] for t in tests])
    for t, a in zip(tests, adj): t["p_holm"] = a
    write_csv(os.path.join(out, "paired_tests.csv"), tests, ["cell", "comparison", "kind", "metric", "n_pairs", "mean_diff", "test", "p", "p_holm", "dz"])
    return agg, tests


def plots(rows, agg, out, suite):
    import matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt
    def get(cell, cfg, m):
        for a in agg:
            if a["cell"] == cell and a["config"] == cfg and a["metric"] == m: return a
    cells = sorted({r["cell"] for r in rows}); first = cells[0]; cfgs = sorted({r["config"] for r in rows if r["cell"] == first})
    if suite.startswith("ablation"):
        fig, ax = plt.subplots(2, 3, figsize=(14, 7))
        for a, (m, title, unit) in zip(ax.ravel(), [("mttr_s", "MTTR (injection -> verified recovered)", "s"), ("availability", "Measured availability", "fraction"), ("benign_loss_rate", "Benign events missing from final DT state", "fraction"),
                                                       ("contamination_rate", "Poisoned events applied", "fraction"), ("zone_mean_mae", "Zone-mean error vs oracle", "signal units"), ("replay_success_rate", "Replay success (settled)", "fraction")]):
            vals = [get(first, c, m) for c in cfgs]; mu = [v["mean"] if v else np.nan for v in vals]
            err = [[(v["mean"] - v["ci95_lo"]) if v and v["ci95_lo"] == v["ci95_lo"] else 0 for v in vals], [(v["ci95_hi"] - v["mean"]) if v and v["ci95_hi"] == v["ci95_hi"] else 0 for v in vals]]
            a.bar(cfgs, mu, yerr=err, capsize=3, color="#4a6fa5"); a.set_title(title, fontsize=10); a.set_ylabel(unit); a.set_xlabel("configuration (95% t-CI)")
        fig.tight_layout(); fig.savefig(os.path.join(out, "ablation.png"), dpi=130); fig.savefig(os.path.join(out, "ablation.svg")); plt.close(fig)
    elif suite == "attacks":
        fig, ax = plt.subplots(figsize=(11, 4.5)); w = 0.2; xs = np.arange(len(cells))
        for k, (m, lab) in enumerate([("trust_precision", "precision"), ("trust_recall", "recall"), ("trust_f1", "F1"), ("false_quarantine_rate", "false-quarantine rate")]):
            ax.bar(xs + k * w, [(get(c, "A3", m) or {"mean": np.nan})["mean"] for c in cells], w, label=lab)
        ax.set_xticks(xs + 1.5 * w); ax.set_xticklabels(cells, rotation=30, ha="right"); ax.set_ylabel("fraction (device x 5 s windows)"); ax.legend(); ax.set_title("Trust quarantine vs hidden ground truth (mean over seeds)")
        fig.tight_layout(); fig.savefig(os.path.join(out, "attacks.png"), dpi=130); fig.savefig(os.path.join(out, "attacks.svg")); plt.close(fig)
    else:
        fig, ax = plt.subplots(1, 3, figsize=(13, 4))
        for c in cfgs:
            for a, (m, lab) in zip(ax, [("mttr_s", "MTTR (s)"), ("benign_loss_rate", "benign loss rate"), ("ckpt_overhead_ratio", "checkpoint overhead (capture time / interval)")]):
                a.plot(range(len(cells)), [(get(x, c, m) or {"mean": np.nan})["mean"] for x in cells], marker="o", label=c); a.set_xticks(range(len(cells))); a.set_xticklabels(cells, rotation=30, ha="right"); a.set_ylabel(lab)
        ax[0].legend(); fig.suptitle(suite); fig.tight_layout(); fig.savefig(os.path.join(out, f"{suite}.png"), dpi=130); fig.savefig(os.path.join(out, f"{suite}.svg")); plt.close(fig)


def versions():
    import scipy, numpy, sklearn, matplotlib
    return {"python": platform.python_version(), "platform": platform.platform(), "numpy": numpy.__version__, "scipy": scipy.__version__, "sklearn": sklearn.__version__,
            "matplotlib": matplotlib.__version__, "cpu_count": os.cpu_count(), "time_utc": datetime.datetime.now(datetime.timezone.utc).isoformat()}


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--suite", default="ablation"); ap.add_argument("--seeds", type=int, default=30)
    ap.add_argument("--out", default=None); ap.add_argument("--config", default=os.path.join(ROOT, "configs", "default.yaml")); ap.add_argument("--seed0", type=int, default=1)
    ap.add_argument("--list", action="store_true"); a = ap.parse_args()
    S = suites(a)
    if a.list: print("\n".join(S)); return
    if a.suite not in S: sys.exit(f"unknown suite {a.suite}; choose from {list(S)}")
    out = a.out or os.path.join(ROOT, "RESULTS", a.suite); os.makedirs(out, exist_ok=True)
    cfg0 = load_config(a.config)
    rows, el = run_suite(a.suite, S[a.suite], a.seeds, out, a.config, a.seed0)
    write_csv(os.path.join(out, "runs.csv"), rows); json.dump(rows, open(os.path.join(out, "runs.json"), "w"), default=str)
    agg, tests = aggregate(rows, out); plots(rows, agg, out, a.suite)
    json.dump(to_dict(cfg0), open(os.path.join(out, "config_snapshot.json"), "w"), indent=1)
    json.dump({"suite": a.suite, "cells": [{"cell": c, "overrides": ov, "configs": cf} for c, ov, cf in S[a.suite]]}, open(os.path.join(out, "suite_definition.json"), "w"), indent=1, default=str)
    json.dump(versions(), open(os.path.join(out, "versions.json"), "w"), indent=1)
    json.dump({"suite": a.suite, "seeds": a.seeds, "seed0": a.seed0, "runs": len(rows), "wall_s": el, "command": f"python -m experiments.run --suite {a.suite} --seeds {a.seeds}",
               "time_model": "virtual clock; probe/restart/restore/replay durations are MODELLED (see config cost.*); checkpoint capture ms, trust-update ms and energy are MEASURED on this host",
               "finished": True}, open(os.path.join(out, "summary.json"), "w"), indent=1)
    print(f"{a.suite}: {len(rows)} runs in {el:.0f}s -> {out}")


if __name__ == "__main__":
    main()
