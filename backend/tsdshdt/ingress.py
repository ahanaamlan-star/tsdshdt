"""Durable ingress: validate -> persist (commit) -> acknowledge. Also derives OBSERVABLE trust evidence.
Never reads ground truth."""
from __future__ import annotations
from collections import defaultdict
from dataclasses import dataclass, field
from statistics import median
from .events import Event, schema_errors, hash_ok, payload_hash
from .trust import WindowObs, clip


@dataclass
class IngestResult:
    status: str                 # accepted | duplicate | corrupted | rejected | id_conflict
    acked: bool                 # True only after the event is durably persisted
    reasons: list = field(default_factory=list)
    s: float = 1.0
    pos: int = 0


class Ingress:
    def __init__(self, log, zones: dict[str, str], trust_cfg, stale_after_s: float = 5.0):
        self.log, self.zones, self.tc, self.stale = log, zones, trust_cfg, stale_after_s
        self.last_seq: dict[str, int] = {}
        self.last_ts: dict[str, float] = {}
        self.zone_vals: dict[str, dict[str, tuple[float, float]]] = defaultdict(dict)
        self.win: dict[str, WindowObs] = defaultdict(WindowObs)
        self.rt_sum: dict[str, float] = defaultdict(float); self.er_sum = defaultdict(float); self.nw_sum = defaultdict(float)
        self.counters = defaultdict(int)

    def _plausibility(self, ev: Event, now: float) -> float:
        z = self.zones.get(ev.device_id, "z0"); vals = self.zone_vals[z]
        v = float(ev.payload["v"])
        peers = [x for d, (x, t) in vals.items() if d != ev.device_id and now - t < 10.0]
        vals[ev.device_id] = (v, now)
        if len(peers) < 3: return 1.0
        m = median(peers); mad = median(abs(x - m) for x in peers)
        zscore = abs(v - m) / (1.4826 * mad + 0.25)
        if zscore <= self.tc.z_soft: return 1.0
        if zscore >= self.tc.z_hard: return 0.0
        return 1.0 - (zscore - self.tc.z_soft) / (self.tc.z_hard - self.tc.z_soft)

    def accept(self, ev: Event, now: float) -> IngestResult:
        c = self.counters; c["received"] += 1
        errs = schema_errors(ev)
        if errs:
            c["rejected_schema"] += 1; return IngestResult("rejected", False, errs, 0.0)
        ev.ingest_ts = now
        w = self.win[ev.device_id]
        if not hash_ok(ev):
            self.log.append(ev, "corrupted"); c["corrupted"] += 1
            w.n += 1; w.reasons.add("HASH_MISMATCH"); return IngestResult("corrupted", True, ["HASH_MISMATCH"], 0.0)
        prior = self.log.get(ev.event_id)
        if prior is not None:
            c["duplicates"] += 1
            reasons = []; s = None
            if prior.payload_hash != ev.payload_hash:
                reasons.append("ID_CONFLICT"); s = 0.0; c["id_conflict"] += 1
            elif ev.event_ts < self.last_ts.get(ev.device_id, 0.0) - self.stale:
                reasons.append("STALE_REPLAY"); s = 0.0; c["stale_replay"] += 1
            if s is not None:
                w.n += 1; w.s_sum += s; w.reasons.update(reasons)
            return IngestResult("id_conflict" if "ID_CONFLICT" in reasons else "duplicate", False, reasons, s if s is not None else 1.0)
        reasons = []
        last = self.last_seq.get(ev.device_id, 0)
        if ev.seq > last + 1: reasons.append("SEQ_GAP"); w.reasons.add("SEQ_GAP")
        s = self._plausibility(ev, now)
        if s < 1.0: reasons.append("IMPLAUSIBLE_VALUE")
        pos, new = self.log.append(ev, "ok")          # <- durable commit BEFORE ack
        if not new: c["duplicates"] += 1; return IngestResult("duplicate", False, [], 1.0)
        c["persisted"] += 1
        if ev.seq > last: self.last_seq[ev.device_id] = ev.seq
        self.last_ts[ev.device_id] = max(self.last_ts.get(ev.device_id, 0.0), ev.event_ts)
        w.n += 1; w.s_sum += s
        self.rt_sum[ev.device_id] += float(ev.payload["rt"]); self.er_sum[ev.device_id] += float(ev.payload["er"]); self.nw_sum[ev.device_id] += float(ev.payload["nw"])
        if s < 1.0: w.reasons.add("IMPLAUSIBLE_VALUE")
        return IngestResult("accepted", True, reasons, s, pos)

    def drain_window(self) -> dict[str, WindowObs]:
        out = {}
        for d in set(self.zones):
            w = self.win.get(d) or WindowObs()
            n = max(1, w.n)
            w.rt_mean = self.rt_sum.get(d, 0.0) / n if w.n else 0.0
            w.err_mean = self.er_sum.get(d, 0.0) / n if w.n else 0.0
            w.net_mean = self.nw_sum.get(d, 0.0) / n if w.n else 1.0
            out[d] = w
        self.win = defaultdict(WindowObs); self.rt_sum = defaultdict(float); self.er_sum = defaultdict(float); self.nw_sum = defaultdict(float)
        return out
