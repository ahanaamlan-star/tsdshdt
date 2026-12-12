"""Digital-twin application state: exactly-once, per-device-FIFO, dependency-respecting event application."""
from __future__ import annotations
import hashlib, json, math
from .events import Event

APPLIED, DUPLICATE, PENDING, REJECTED = "APPLIED", "DUPLICATE", "PENDING", "REJECTED"


class DTState:
    def __init__(self, zones: dict[str, str] | None = None, task_records=200, task_dims=16, naive=False):
        self.naive = naive          # naive = no sequencing machinery (A0/A1): accept anything newer than last seen
        self.zones = zones or {}
        self.offsets: dict[str, int] = {}        # device -> last applied seq (contiguous)
        self.pos: dict[str, int] = {}            # device -> log position of last applied event
        self.n_applied = 0
        self.asum: dict[str, float] = {}         # per-device value sum
        self.acnt: dict[str, int] = {}
        self.zsum: dict[str, float] = {}         # virtual-asset zone aggregates
        self.zcnt: dict[str, int] = {}
        self.pending: dict[str, dict[int, dict]] = {}   # device -> seq -> event json (gap / dependency hold)
        self.skipped_gaps = 0                    # seqs declared unrecoverable
        self.dep_skipped = 0                     # events skipped because a causal dependency could not be satisfied
        self.tasks = [[0.0] * task_dims for _ in range(task_records)]  # DT task records (|T| x dims)
        self.dup_suppressed = 0
        self.applied_ids = None                  # optional diagnostic set (simulator only; never part of a snapshot)

    # ---- application -----------------------------------------------------------------------
    def _deps_ok(self, ev: Event) -> bool:
        return not ev.deps or all(self.offsets.get(d, 0) >= s for d, s in ev.deps)

    def _do_apply(self, ev: Event):
        d = ev.device_id; v = float(ev.payload["v"])
        self.offsets[d] = ev.seq; self.pos[d] = max(self.pos.get(d, 0), ev.pos)
        self.asum[d] = self.asum.get(d, 0.0) + v; self.acnt[d] = self.acnt.get(d, 0) + 1
        z = self.zones.get(d, "z0")
        self.zsum[z] = self.zsum.get(z, 0.0) + v; self.zcnt[z] = self.zcnt.get(z, 0) + 1
        i = self.n_applied % len(self.tasks) if self.tasks else 0
        if self.tasks: self.tasks[i][ev.seq % len(self.tasks[i])] = v
        self.n_applied += 1
        if self.applied_ids is not None: self.applied_ids.add(ev.event_id)

    def apply(self, ev: Event) -> str:
        d = ev.device_id; last = self.offsets.get(d, 0)
        if ev.seq <= last: self.dup_suppressed += 1; return DUPLICATE
        if self.naive:
            self.skipped_gaps += ev.seq - last - 1; self._do_apply(ev); return APPLIED
        if ev.seq == last + 1 and self._deps_ok(ev):
            self._do_apply(ev); self._drain(d); return APPLIED
        pend = self.pending.setdefault(d, {})
        if ev.seq in pend: self.dup_suppressed += 1; return DUPLICATE
        pend[ev.seq] = ev.to_json() | {"pos": ev.pos}
        return PENDING

    def _drain(self, d0: str):
        """Apply any pending events that have become ready (own FIFO or newly satisfied dependencies)."""
        progress = True
        while progress:
            progress = False
            for d, pend in list(self.pending.items()):
                while pend:
                    nxt = self.offsets.get(d, 0) + 1
                    j = pend.get(nxt)
                    if j is None: break
                    ev = Event.from_json(j)
                    if not self._deps_ok(ev): break
                    del pend[nxt]; self._do_apply(ev); progress = True
                if not pend: self.pending.pop(d, None)

    def skip_gaps(self, devices: set[str] | None = None, now: float | None = None, timeout: float = 0.0) -> int:
        """Release held events. Gaps / unsatisfiable dependencies older than `timeout` (relative to `now`) are declared
        unrecoverable and skipped so a stream cannot stall forever; recent ones are left pending (they may still arrive)."""
        skipped = 0
        stale = lambda j: now is None or now - j["event_ts"] >= timeout
        for d in list(self.pending):
            if devices is not None and d not in devices: continue
            pend = self.pending.get(d, {})
            while pend:
                nxt = self.offsets.get(d, 0) + 1
                if nxt in pend:
                    ev = Event.from_json(pend[nxt])
                    if self._deps_ok(ev): del pend[nxt]; self._do_apply(ev); continue
                    if stale(pend[nxt]): del pend[nxt]; self.offsets[d] = nxt; self.dep_skipped += 1; skipped += 1; continue
                    break
                lo = min(pend)
                if not stale(pend[lo]): break
                skipped += lo - nxt; self.skipped_gaps += lo - nxt; self.offsets[d] = lo - 1
            if not pend: self.pending.pop(d, None)
        self._drain("")
        return skipped

    def skip_gap(self, dev: str, upto: int, n: int):
        self.skipped_gaps += n; self.offsets[dev] = upto

    def pending_count(self) -> int: return sum(len(p) for p in self.pending.values())

    # ---- snapshot / invariants -----------------------------------------------------------
    def snapshot(self) -> dict:
        return {"offsets": dict(self.offsets), "pos": dict(self.pos), "n_applied": self.n_applied, "asum": dict(self.asum), "acnt": dict(self.acnt),
                "zsum": dict(self.zsum), "zcnt": dict(self.zcnt), "pending": {d: {str(k): dict(v) for k, v in p.items()} for d, p in self.pending.items()},
                "skipped_gaps": self.skipped_gaps, "dep_skipped": self.dep_skipped, "tasks": [list(r) for r in self.tasks],
                "dup_suppressed": self.dup_suppressed, "zones": dict(self.zones)}

    @classmethod
    def from_snapshot(cls, s: dict, naive: bool = False) -> "DTState":
        o = cls(s.get("zones"), 0, 0, naive=naive)
        o.offsets = {k: int(v) for k, v in s["offsets"].items()}; o.pos = {k: int(v) for k, v in s["pos"].items()}
        o.n_applied = s["n_applied"]; o.asum = s["asum"]; o.acnt = {k: int(v) for k, v in s["acnt"].items()}
        o.zsum = s["zsum"]; o.zcnt = {k: int(v) for k, v in s["zcnt"].items()}
        o.pending = {d: {int(k): v for k, v in p.items()} for d, p in s.get("pending", {}).items()}
        o.skipped_gaps = s.get("skipped_gaps", 0); o.dep_skipped = s.get("dep_skipped", 0); o.tasks = s["tasks"]; o.dup_suppressed = s.get("dup_suppressed", 0)
        return o

    def invariants(self) -> list[str]:
        bad = []
        if sum(self.acnt.values()) != self.n_applied: bad.append("COUNT_MISMATCH")
        if any(v < 0 for v in self.offsets.values()): bad.append("NEG_OFFSET")
        if sum(self.zcnt.values()) != self.n_applied: bad.append("ZONE_COUNT_MISMATCH")
        for d, p in self.pending.items():
            if any(s <= self.offsets.get(d, 0) for s in p): bad.append("PENDING_BEHIND_OFFSET")
        if any(not math.isfinite(x) for x in self.asum.values()): bad.append("NONFINITE")
        return bad

    def zone_means(self) -> dict[str, float]:
        return {z: self.zsum[z] / self.zcnt[z] for z in self.zcnt if self.zcnt[z] > 0}

    def state_hash(self) -> str:
        core = {"o": sorted(self.offsets.items()), "n": self.n_applied, "z": sorted((k, round(v, 6)) for k, v in self.zsum.items())}
        return hashlib.sha256(json.dumps(core).encode()).hexdigest()[:16]


def _skip_to(self: DTState, dev: str, seq: int):
    """Advance a device offset past an event that is deliberately NOT applied (expired / unrecoverable)."""
    if seq > self.offsets.get(dev, 0):
        self.offsets[dev] = seq
    self._drain(dev)

DTState.skip_to = _skip_to
