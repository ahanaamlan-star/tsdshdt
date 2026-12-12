"""Threshold calibration on SEPARATE calibration seeds (1001..), then evaluation on test seeds (1..N) with the chosen threshold.
Selection rule: maximise mean F1 over attack scenarios subject to false-quarantine rate <= 5% on the calibration seeds."""
import json, os, sys, csv
import numpy as np
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, os.path.join(ROOT, "backend")); sys.path.insert(0, ROOT)
import multiprocessing as mp
from tsdshdt.config import load_config
from tsdshdt.sim import run_one
from experiments.stats import summarize

ATT = [("single", {}), ("collusion", {}), ("onoff", {}), ("highcompromised", {}), ("replay", {}), ("poison", {"attack_intensity": 2.5}), ("poison", {"attack_intensity": 6.0}), ("none", {})]
THETAS = [0.3, 0.4, 0.5, 0.6, 0.7, 0.8]


def task(t):
    theta, att, ov, seed = t
    c = load_config(os.path.join(ROOT, "configs", "default.yaml"), {"sim": {"scenario": "none", "attack": att, **ov}, "trust": {"theta_low": theta}})
    r = run_one(c, seed, "A5"); return {"theta": theta, "attack": att + (f"@{ov['attack_intensity']}" if ov else ""), "seed": seed, **{k: r[k] for k in ("trust_precision", "trust_recall", "trust_f1", "false_quarantine_rate", "trust_detection_delay_s")}}


def run(tasks):
    with mp.get_context("fork").Pool(2) as p: return p.map(task, tasks, chunksize=4)


def main(cal_seeds=10, test_seeds=30, out=None):
    out = out or os.path.join(ROOT, "RESULTS", "calibration"); os.makedirs(out, exist_ok=True)
    cal = run([(th, a, ov, 1001 + s) for th in THETAS for a, ov in ATT for s in range(cal_seeds)])
    table = []
    for th in THETAS:
        sub = [r for r in cal if r["theta"] == th and r["attack"] != "none"]; ben = [r for r in cal if r["theta"] == th]
        table.append({"theta_low": th, "mean_f1": float(np.nanmean([r["trust_f1"] for r in sub])), "mean_recall": float(np.nanmean([r["trust_recall"] for r in sub])), "mean_precision": float(np.nanmean([r["trust_precision"] for r in sub])),
                      "mean_false_quarantine": float(np.nanmean([r["false_quarantine_rate"] for r in ben]))})
    feas = [t for t in table if t["mean_false_quarantine"] <= 0.05]
    chosen = max(feas, key=lambda t: t["mean_f1"])["theta_low"] if feas else 0.4
    test = run([(th, a, ov, 1 + s) for th in (0.4, chosen) for a, ov in ATT for s in range(test_seeds)])
    res = {"calibration_seeds": f"1001..{1000 + cal_seeds}", "test_seeds": f"1..{test_seeds}", "selection_rule": "max mean F1 s.t. mean false-quarantine <= 0.05 (calibration seeds only)",
           "calibration_table": table, "chosen_theta_low": chosen, "default_theta_low": 0.4, "test": {}}
    for th in sorted({0.4, chosen}):
        res["test"][str(th)] = {}
        for a in sorted({r["attack"] for r in test}):
            sub = [r for r in test if r["theta"] == th and r["attack"] == a]; res["test"][str(th)][a] = {m: summarize([r[m] for r in sub]) for m in ("trust_precision", "trust_recall", "trust_f1", "false_quarantine_rate", "trust_detection_delay_s")}
    json.dump(res, open(os.path.join(out, "calibration.json"), "w"), indent=1)
    with open(os.path.join(out, "calibration_runs.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(cal[0])); w.writeheader(); w.writerows(cal)
    json.dump({"suite": "calibration", "finished": True, "command": "python -m experiments.calibrate", "time_model": "virtual clock simulator; trust metrics do not depend on modelled costs"}, open(os.path.join(out, "summary.json"), "w"), indent=1)
    print("calibration ->", out, "chosen", chosen); return res


if __name__ == "__main__":
    main()
