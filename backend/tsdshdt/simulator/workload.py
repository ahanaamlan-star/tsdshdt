"""Deterministic sensor workload + attack/fault generator (evaluator-side; holds ground truth).
Same seed => identical events, attacks and fault schedule for every configuration (paired design)."""
from __future__ import annotations
import math
from dataclasses import dataclass, field
import numpy as np
from ..events import Event, make_event
from ..evaluator.groundtruth import GroundTruth, BENIGN, COMPROMISED, RECOMMENDER, REPLAYER

SIGMA_REF = 0.5


@dataclass
class Fault:
    kind: str                 # crash | pressure | partition
    t: float
    dur: float = 0.0
    restart_failures: int = 0
    outage_s: float = 0.0     # forced unavailability (long outage / no capacity)
    resource: str = "cpu"     # for pressure: cpu | mem


@dataclass
class Workload:
    seed: int
    devices: list
    zones: dict
    neighbours: dict
    events_by_sec: list        # index s -> events with event_ts in [s, s+1) delivered at s+1
    gt: GroundTruth
    faults: list
    modes: dict
    attackers: set
    telemetry: np.ndarray      # per-second [cpu, mem, err, net] baseline noise
    cfg: object = None
    zone_base: dict = field(default_factory=dict)

    def signal(self, zone: str, t: float) -> float:
        return self.zone_base[zone] + 2.0 * math.sin(2 * math.pi * t / 120.0 + hash(zone) % 7 * 0.0 + int(zone[1:]) * 0.9)

    def recommend(self, j: str, i: str, vj: float, vi: float, t: float) -> float:
        """Recommendation emitted by device j about neighbour i (device behaviour; the trust engine only sees the score)."""
        m = self.modes.get(j, "normal")
        if m in ("collusion", "poison", "onoff"):
            return 1.0 if i in self.attackers else 0.0
        if m == "badmouth":
            return 1.0 if i in self.attackers else 0.0
        return max(0.0, 1.0 - abs(vj - vi) / (4 * SIGMA_REF))


def make_faults(rng, sc) -> list[Fault]:
    s = sc.scenario; d = sc.duration_s; out: list[Fault] = []
    rf = lambda: int(rng.random() < 0.3)
    if s == "mixed":
        out = [Fault("crash", float(rng.uniform(40, 65)), restart_failures=rf()),
               Fault("pressure", float(rng.uniform(110, 135)), dur=25, resource="cpu"),
               Fault("partition", float(rng.uniform(170, 190)), dur=15),
               Fault("crash", float(rng.uniform(225, 250)), restart_failures=rf())]
    elif s == "crash_only":
        out = [Fault("crash", float(rng.uniform(40, 60)), restart_failures=rf()), Fault("crash", float(rng.uniform(120, 150)), restart_failures=rf()),
               Fault("crash", float(rng.uniform(210, 240)), restart_failures=rf())]
    elif s == "long_outage":
        out = [Fault("crash", float(rng.uniform(40, 60)), outage_s=3 * sc.retention_s / 1.5 if sc.retention_s < 200 else 1.5 * sc.retention_s)]
    elif s == "partition":
        out = [Fault("partition", float(rng.uniform(60, 90)), dur=60.0)]
    elif s == "partition_crash":
        t = float(rng.uniform(60, 80)); out = [Fault("partition", t, dur=40.0), Fault("crash", t + 10, restart_failures=0)]
    elif s == "pressure_only":
        out = [Fault("pressure", float(rng.uniform(60, 80)), dur=25, resource="cpu"), Fault("pressure", float(rng.uniform(160, 190)), dur=25, resource="mem")]
    return sorted(out, key=lambda f: f.t)


def generate(seed: int, cfg, t0: float = 0.0, seq0: dict | None = None) -> Workload:
    sc = cfg.sim
    rng = np.random.default_rng(seed)
    n = sc.n_devices; zs = max(2, sc.zone_size)
    devices = [f"d{i:04d}" for i in range(n)]
    zones = {d: f"z{i // zs}" for i, d in enumerate(devices)}
    nb = {d: [e for e in devices if zones[e] == zones[d] and e != d] for d in devices}
    zone_base = {z: 20.0 + 5 * int(z[1:]) for z in set(zones.values())}
    modes = {d: "normal" for d in devices}
    for d in devices:                       # benign behavioural diversity
        r = rng.random()
        if r < 0.10: modes[d] = "noisy"
        elif r < 0.20: modes[d] = "intermittent"
    # attackers spread round-robin across zones (minority per zone)
    attackers: set[str] = set()
    k = {"none": 0, "single": 1, "highcompromised": 1}.get(sc.attack, max(1, int(round(sc.attack_frac * n))))
    if sc.attack != "none":
        by_zone: dict[str, list[str]] = {}
        for d in devices: by_zone.setdefault(zones[d], []).append(d)
        order = []
        for i in range(zs):
            for z in sorted(by_zone):
                if i < len(by_zone[z]): order.append(by_zone[z][i])
        # rotate so attacker identity depends on seed
        shift = int(rng.integers(0, len(order)))
        order = order[shift:] + order[:shift]
        attackers = set(order[:k])
    gt = GroundTruth()
    t_a = t0 + (sc.attack_start_s if sc.attack != "highcompromised" else max(sc.attack_start_s, 120.0))
    for a in attackers:
        mode = {"collusion": "collusion", "poison": "poison", "onoff": "onoff", "badmouth": "badmouth", "replay": "replay",
                "single": "single", "highcompromised": "single"}[sc.attack]
        modes[a] = mode
        if mode == "badmouth": gt.intervals[a] = [(0.0, 1e9, RECOMMENDER)]
        elif mode == "replay": gt.intervals[a] = [(t_a, 1e9, REPLAYER)]
        elif mode == "onoff":
            gt.intervals[a] = [(s, min(s + 20.0, 1e9), COMPROMISED) for s in np.arange(t_a, t0 + sc.duration_s + 30, 30.0)]
        else: gt.intervals[a] = [(t_a, 1e9, COMPROMISED)]
    faults = make_faults(rng, sc)
    gt.faults = [(f.kind, f.t, f.dur) for f in faults]
    dur = int(sc.duration_s)
    ev_by_sec: list[list[Event]] = [[] for _ in range(dur + 40)]
    seqs = {d: (seq0 or {}).get(d, 0) for d in devices}
    hist: dict[str, list[Event]] = {d: [] for d in devices}
    last_ev: dict[str, Event] = {}
    per_sec = max(1, int(round(sc.rate_hz)))
    bias_all = sc.attack_intensity * SIGMA_REF
    dev_off = {d: float(rng.normal(0, 0.2)) for d in devices}
    for s in range(dur):
        for d in devices:
            m = modes[d]
            if m == "intermittent" and rng.random() < 0.4: continue
            for k2 in range(per_sec):
                t = t0 + s + (k2 + rng.random()) / per_sec
                seqs[d] += 1
                z = zones[d]
                sd = 0.8 * SIGMA_REF if m == "noisy" else 0.3 * SIGMA_REF + 0.0
                v = zone_base[z] + 2.0 * math.sin(2 * math.pi * t / 120.0 + int(z[1:]) * 0.9) + dev_off[d] + rng.normal(0, 0.3 if m != "noisy" else 0.8)
                bad = gt.label_at(d, t) == COMPROMISED
                if bad: v += bias_all * (1.0 + (0.05 * rng.normal() if m in ("collusion", "poison", "onoff") else 0.0))
                rt = float(max(1.0, rng.normal(40.0, 4.0 if m != "noisy" else 10.0)))
                er = float(rng.random() < (0.01 if m != "noisy" else 0.04))
                nw = float(np.clip(rng.normal(0.97, 0.02), 0, 1))
                deps = None
                if d in last_ev and rng.random() < 0.05 and nb[d]:    # 5% of events depend on a neighbour's latest event
                    j = nb[d][int(rng.integers(0, len(nb[d])))]
                    if j in last_ev and last_ev[j].event_ts < t: deps = [[j, last_ev[j].seq]]
                ev = make_event(d, seqs[d], t, {"v": round(float(v), 4), "rt": round(rt, 2), "er": er, "nw": round(nw, 3)}, deps)
                ev_by_sec[s].append(ev); last_ev[d] = ev; hist[d].append(ev)
                (gt.poison_ids if bad else gt.benign_ids).add(ev.event_id)
            if m == "replay" and gt.label_at(d, t0 + s) == REPLAYER and hist[d]:
                old = hist[d][int(rng.integers(0, max(1, len(hist[d]) - 10)))]
                if rng.random() < 0.5:   # forged payload under a stale id
                    p = dict(old.payload); p["v"] = round(p["v"] + bias_all, 4)
                    from ..events import make_event as me
                    f = me(old.device_id, old.seq, old.event_ts, p); ev_by_sec[s].append(f)
                else:
                    import copy; ev_by_sec[s].append(copy.copy(old))
    # network duplicates (1%) and delayed (1%, 1-5 s) deliveries -> exercise idempotency / ordering
    import copy
    for s in range(dur):
        for ev in list(ev_by_sec[s]):
            r = rng.random()
            if r < sc.dup_rate: ev_by_sec[s].append(copy.copy(ev))
            elif r < sc.dup_rate + sc.delay_rate:
                ev_by_sec[s].remove(ev); ev_by_sec[s + int(rng.integers(1, 6))].append(ev)
    tel = np.stack([np.clip(rng.normal(0.38, 0.03, dur + 40), 0, 1), np.clip(rng.normal(0.45, 0.02, dur + 40), 0, 1),
                    np.clip(rng.normal(0.01, 0.005, dur + 40), 0, 1), np.clip(rng.normal(0.97, 0.01, dur + 40), 0, 1)], axis=1)
    return Workload(seed, devices, zones, nb, ev_by_sec, gt, faults, modes, attackers, tel, cfg, zone_base)
