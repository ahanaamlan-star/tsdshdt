"""LIVE-PROCESS experiment: each run starts a real DT-worker OS process, real SQLite durable log, real checksummed checkpoint files,
kills the worker with SIGKILL, and measures wall-clock detection/recovery. Events are fed from the deterministic workload at 1x real time
directly to the ingress (the MQTT path is covered by tests/test_integration_mqtt.py). This is process-level, not container-level, evidence.
python -m experiments.live_run --seeds 3"""
import argparse, copy, csv, json, os, shutil, sys, tempfile, threading, time
import numpy as np
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, os.path.join(ROOT, "backend")); sys.path.insert(0, ROOT)
from tsdshdt.config import load_config
from tsdshdt.simulator.workload import generate
from app.pipeline import LiveSystem
from app.runtime import ProcessRuntime
from experiments.stats import summarize, paired, holm

PORT = 19500


def one(name, seed, attack, port, kill_at=14.0, total=45.0, probe=(3.0, 3, 1.0, 2)):
    cfg = load_config(os.path.join(ROOT, "configs", "default.yaml"), {"sim": {"n_devices": 24, "zone_size": 8, "scenario": "none", "attack": attack, "attack_start_s": 3.0, "duration_s": total + 5, "tau_chk_s": 5.0}})
    wl = generate(seed, cfg); devs = wl.devices
    d = tempfile.mkdtemp(prefix="live_")
    try:
        s = LiveSystem(cfg, d, wl.zones, wl.neighbours, name, ProcessRuntime(port=port)); s.live.update(liveness_period_s=probe[0], liveness_threshold=probe[1], probe_period_s=probe[2], probe_threshold=probe[3])
        s.start_threads(); t0 = time.time(); killed = False; epoch = t0; sent = 0
        for sec in range(int(total)):
            tick = time.time()
            for ev in wl.events_by_sec[sec]:
                e = copy.copy(ev); e.event_ts = epoch + ev.event_ts; s.on_event(e.to_json()); sent += 1
            if not killed and time.time() - t0 >= kill_at: s.inject("kill_worker"); killed = True
            time.sleep(max(0.0, 1.0 - (time.time() - tick)))
        time.sleep(1.0)
        out = s.orch.outcomes[-1] if s.orch.outcomes else None
        try: st = s.client.get("/state")[1]; applied = st["n_applied"]
        except Exception: applied = 0
        ok_ids = {e.event_id for e in s.log.all_ok()}
        B, P = {i for i in wl.gt.benign_ids if i in ok_ids}, {i for i in wl.gt.poison_ids if i in ok_ids}
        T = time.time() - t0
        res = {"config": name, "seed": seed, "attack": attack, "outcome": out.outcome if out else "NO_RECOVERY", "mttd_s": (out.t_detect - out.t_inject) if out else float("nan"),
               "mttr_s": out.mttr if out else float("nan"), "availability": s.availability(), "events_persisted": len(ok_ids), "events_applied_in_worker": applied,
               "missing_from_worker": len(ok_ids) - applied, "missing_rate": (len(ok_ids) - applied) / max(1, len(ok_ids)),
               "restore_ms": out.restore_ms if out else float("nan"), "replay_eligible": out.replay.eligible if out and out.replay else 0, "replay_applied": out.replay.applied if out and out.replay else 0,
               "replay_duration_s": out.replay.duration_s if out and out.replay else float("nan"), "quarantined": len(s.qm.held), "ckpt_count": len(s.ckpt.items), "wall_s": T}
        s.stop(); s.runtime.kill(); return res
    finally:
        shutil.rmtree(d, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--seeds", type=int, default=3); ap.add_argument("--out", default=os.path.join(ROOT, "RESULTS", "live_process"))
    ap.add_argument("--attack", default="none"); a = ap.parse_args(); os.makedirs(a.out, exist_ok=True); rows = []
    for name in ["A0", "A1", "A2", "A3", "A4", "A5"]:
        for s in range(1, a.seeds + 1):
            r = one(name, s, a.attack, PORT + s); rows.append(r); print(name, s, {k: (round(v, 2) if isinstance(v, float) else v) for k, v in r.items() if k in ("outcome", "mttd_s", "mttr_s", "availability", "missing_rate")}, flush=True)
            json.dump({"done": len(rows), "total": 6 * a.seeds}, open(os.path.join(a.out, "progress.json"), "w"))
    with open(os.path.join(a.out, "runs.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
    agg = {n: {m: summarize([r[m] for r in rows if r["config"] == n]) for m in ("mttd_s", "mttr_s", "availability", "missing_rate", "restore_ms", "replay_duration_s")} for n in ["A0", "A1", "A2", "A3", "A4", "A5"]}
    json.dump(agg, open(os.path.join(a.out, "aggregate.json"), "w"), indent=1)
    json.dump({"suite": "live_process", "seeds": a.seeds, "runs": len(rows), "finished": True, "command": f"python -m experiments.live_run --seeds {a.seeds}", "attack": a.attack,
               "time_model": "REAL wall-clock on this host with a real worker OS process (SIGKILL). Probe timings are live-demo settings: baseline liveness 3 s x 3, micro health 1 s x 2. Process-level, not container-level.",
               "caveat": "few seeds; single kill per run; synthetic sensor streams; amqtt/Docker not involved in these runs"}, open(os.path.join(a.out, "summary.json"), "w"), indent=1)
    print("done", a.out)

if __name__ == "__main__":
    main()
