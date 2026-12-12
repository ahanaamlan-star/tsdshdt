"""Trust engine: direct, indirect, contextual and composite trust.
INPUT BOUNDARY: this module sees only observable WindowObs records. It must never import or read
ground-truth labels (enforced by tests/test_groundtruth_isolation.py)."""
from __future__ import annotations
import math
from dataclasses import dataclass, field
from typing import Optional
from .config import TrustCfg


def clip(x, lo=0.0, hi=1.0): return lo if x < lo else hi if x > hi else x
def sigmoid(x): return 1.0 / (1.0 + math.exp(-x)) if x > -500 else 0.0


@dataclass
class WindowObs:
    """Observable evidence about one device in one trust window."""
    n: int = 0                  # events seen
    s_sum: float = 0.0          # sum of per-event interaction outcomes S_k in [0,1]
    rt_mean: float = 0.0
    err_mean: float = 0.0
    net_mean: float = 1.0
    recs: dict = field(default_factory=dict)   # target_device -> list of recommendation scores in [0,1] emitted BY this device
    reasons: set = field(default_factory=set)  # observable flags: HASH_MISMATCH, ID_CONFLICT, STALE_REPLAY, SEQ_GAP, IMPLAUSIBLE_VALUE


@dataclass
class TrustRecord:
    device: str
    t: float
    td: float
    tid: Optional[float]
    tc: float
    teff: float
    confidence: float
    cold_start: bool
    decision_score: float
    reasons: list
    evidence: dict


def capped_normalised(weights: list[float], cap: float) -> list[float]:
    """Normalise weights so no entry exceeds `cap` share (iterative water-filling). Zero total -> []."""
    n = len(weights)
    tot = sum(weights)
    if n == 0 or tot <= 0: return []
    if cap * n < 1.0: cap = 1.0 / n  # infeasible cap -> uniform
    w = [x / tot for x in weights]
    for _ in range(n + 1):
        over = [i for i, x in enumerate(w) if x > cap + 1e-12]
        if not over: break
        excess = sum(w[i] - cap for i in over)
        for i in over: w[i] = cap
        free = [i for i in range(n) if w[i] < cap - 1e-12]
        fs = sum(w[i] for i in free)
        if not free or fs <= 0: break
        for i in free: w[i] += excess * w[i] / fs
    return w


def aggregate(values: list[float], weights: list[float], mode: str, trim: float) -> Optional[float]:
    if not values: return None
    if mode == "weighted" or len(values) < 3:
        s = sum(weights); return None if s <= 0 else sum(v * w for v, w in zip(values, weights)) / s
    order = sorted(range(len(values)), key=lambda i: values[i])
    if mode == "median":
        half = sum(weights) / 2.0; acc = 0.0
        for i in order:
            acc += weights[i]
            if acc >= half: return values[i]
    k = int(len(values) * trim)  # trimmed weighted mean
    keep = order[k: len(order) - k] or order
    s = sum(weights[i] for i in keep)
    return None if s <= 0 else sum(values[i] * weights[i] for i in keep) / s


class TrustEngine:
    def __init__(self, cfg: TrustCfg, neighbours: dict[str, list[str]]):
        self.cfg = cfg
        self.neighbours = neighbours
        self.hist: dict[str, list[tuple[float, float]]] = {}   # device -> [(t, S_window)]
        self.td: dict[str, float] = {}
        self.teff: dict[str, float] = {}                       # previous-window composite (recommender weight)
        self.cred: dict[str, float] = {}                       # recommender credibility
        self.records: dict[str, TrustRecord] = {}
        self.updates = 0

    # -- components -------------------------------------------------------------------------
    def direct(self, dev: str, t: float, obs: WindowObs) -> float:
        c = self.cfg
        h = self.hist.setdefault(dev, [])
        if obs.n > 0:
            h.append((t, clip(obs.s_sum / obs.n)))
            if len(h) > c.history_n: del h[: len(h) - c.history_n]
        prev = self.td.get(dev, c.prior)
        if not h: return prev
        ws = [math.exp(-c.lam * (t - tk)) for tk, _ in h]
        avg = sum(w * s for w, (_, s) in zip(ws, h)) / sum(ws)
        return clip(c.alpha * avg + (1 - c.alpha) * prev)

    def contextual(self, obs: WindowObs) -> float:
        c = self.cfg
        if obs.n == 0: return c.prior
        drt = clip(abs(obs.rt_mean - c.rt_ref_ms) / c.rt_ref_ms)
        b1, b2, b3 = c.beta
        return sigmoid(c.gamma * (b1 * (1 - drt) + b2 * (1 - clip(obs.err_mean)) + b3 * clip(obs.net_mean) - c.theta_ctx))

    def indirect(self, dev: str, all_obs: dict[str, WindowObs]) -> tuple[Optional[float], dict]:
        """Weighted peer recommendations. q_j = previous-window trust of recommender j x credibility; capped; robust aggregation."""
        c = self.cfg
        vals, qs, who = [], [], []
        for j in self.neighbours.get(dev, []):
            o = all_obs.get(j)
            if not o or dev not in o.recs or not o.recs[dev]: continue
            r = sum(o.recs[dev]) / len(o.recs[dev])
            q = self.teff.get(j, c.prior) * self.cred.get(j, 1.0)   # PREVIOUS-window trust: no same-window feedback
            vals.append(clip(r)); qs.append(q); who.append(j)
        w = capped_normalised(qs, c.recommender_cap)
        if not w: return None, {"recommenders": 0}
        capped = sum(1 for q, wi in zip(qs, w) if sum(qs) > 0 and q / sum(qs) > c.recommender_cap + 1e-9)
        return aggregate(vals, w, c.aggregation, c.trim_frac), {"recommenders": len(vals), "capped": capped}

    def _update_credibility(self, all_obs: dict[str, WindowObs], consensus: dict[str, float]):
        """Recommender credibility: how far a device's recommendations sit from the robust consensus about each target."""
        for j, o in all_obs.items():
            devs = [abs(sum(v) / len(v) - consensus[t]) for t, v in o.recs.items() if v and t in consensus]
            if devs: self.cred[j] = clip(1.0 - 2.0 * sum(devs) / len(devs))

    # -- composite --------------------------------------------------------------------------
    def update(self, t: float, all_obs: dict[str, WindowObs]) -> dict[str, TrustRecord]:
        c = self.cfg
        # robust consensus of recommendations per target (median of reported means) to rate recommenders
        by_target: dict[str, list[float]] = {}
        for o in all_obs.values():
            for tgt, v in o.recs.items():
                if v: by_target.setdefault(tgt, []).append(sum(v) / len(v))
        consensus = {k: sorted(v)[len(v) // 2] for k, v in by_target.items()}
        self._update_credibility(all_obs, consensus)
        out = {}
        w1, w2, w3 = c.omega
        new_teff = {}
        for dev, o in all_obs.items():
            td = self.direct(dev, t, o); self.td[dev] = td
            tid, ev = self.indirect(dev, all_obs)
            tc = self.contextual(o)
            if tid is None:                                  # unavailable -> renormalise, never divide by zero
                teff = (w1 * td + w3 * tc) / (w1 + w3)
            else:
                teff = w1 * td + w2 * tid + w3 * tc
            teff = clip(teff)
            n_hist = len(self.hist.get(dev, []))
            conf = clip(n_hist / c.min_obs_conf)
            cold = n_hist < c.min_obs_conf
            score = conf * teff + (1 - conf) * c.prior       # absence of history is not proof of trust
            reasons = []
            if cold: reasons.append("COLD_START")
            if tid is None: reasons.append("INDIRECT_UNAVAILABLE")
            if ev.get("capped"): reasons.append("RECOMMENDER_CAPPED")
            if td < c.theta_low: reasons.append("LOW_DIRECT")
            if tid is not None and tid < c.theta_low: reasons.append("LOW_INDIRECT")
            if tc < c.theta_low: reasons.append("LOW_CONTEXT")
            reasons += sorted(o.reasons)
            rec = TrustRecord(dev, t, td, tid, tc, teff, conf, cold, score, reasons,
                              {"n_events": o.n, "rt": o.rt_mean, "err": o.err_mean, "net": o.net_mean, **ev,
                               "credibility": self.cred.get(dev, 1.0)})
            out[dev] = rec; new_teff[dev] = teff
        self.teff.update(new_teff)
        self.records.update(out)
        self.updates += 1
        return out

    def score(self, dev: str) -> float:
        r = self.records.get(dev)
        return r.decision_score if r else self.cfg.prior


class QuarantineManager:
    """Hold (not discard) events from low-trust sources, with hysteresis and a manual review/release path."""
    def __init__(self, cfg: TrustCfg):
        self.cfg = cfg
        self.held: set[str] = set()
        self.manual_release: set[str] = set()
        self.log: list[dict] = []

    def evaluate(self, t: float, recs: dict[str, TrustRecord]):
        for d, r in recs.items():
            if d in self.manual_release: continue
            if d not in self.held and not r.cold_start and r.decision_score < self.cfg.theta_low:
                self.held.add(d); self.log.append({"t": t, "device": d, "action": "QUARANTINE", "score": r.decision_score, "reasons": r.reasons})
            elif d in self.held and r.decision_score >= self.cfg.theta_low + self.cfg.release_margin:
                self.held.discard(d); self.log.append({"t": t, "device": d, "action": "AUTO_RELEASE", "score": r.decision_score})

    def release(self, d: str, t: float = 0.0):
        self.held.discard(d); self.manual_release.add(d); self.log.append({"t": t, "device": d, "action": "MANUAL_RELEASE"})

    def is_held(self, d: str) -> bool: return d in self.held
