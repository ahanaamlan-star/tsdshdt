"""Causality-preserving replay. Per-device FIFO + declared cross-device dependencies are HARD constraints;
trust / deadline / age only order streams that are already causally ready."""
from __future__ import annotations
import heapq
from collections import defaultdict, deque
from dataclasses import dataclass, field
from .events import Event
from .twin import DTState, APPLIED, DUPLICATE, PENDING


@dataclass
class ReplayStats:
    eligible: int = 0
    applied: int = 0
    duplicate_suppressed: int = 0
    held_quarantine: int = 0
    expired_retention: int = 0     # older than retention at recovery start (excluded from denominator)
    expired_deadline: int = 0      # became stale while waiting in the replay queue (in denominator, not applied)
    unrecoverable_gaps: int = 0
    blocked_dependency: int = 0
    handed_over: int = 0           # recent gap/dependency-blocked events handed to the live path (state.pending)
    duration_s: float = 0.0
    eligible_ids: set = field(default_factory=set)   # event ids counted in the denominator (for settled success)
    order: list = field(default_factory=list)   # (device, seq) applied order (kept only if record_order)

    @property
    def success_rate(self) -> float:
        return self.applied / self.eligible if self.eligible else float("nan")


def priority(ev: Event, now: float, trust: float, deadline_s: float, retention_s: float, w=(0.5, 0.35, 0.15)) -> float:
    age = max(0.0, now - ev.event_ts)
    urgency = min(1.0, max(0.0, age / deadline_s))
    return w[0] * trust + w[1] * urgency + w[2] * min(1.0, age / retention_s)


class ReplayEngine:
    def __init__(self, sim_cfg, cost_cfg, policy: str = "fifo"):
        self.sc, self.cc, self.policy = sim_cfg, cost_cfg, policy   # policy: fifo | trust

    def run(self, state: DTState, events: list[Event], now: float, trust_score=lambda d: 0.5, is_held=lambda d: False,
            advance=lambda dt: None, fetch_new=lambda: [], record_order=False, on_apply=None) -> ReplayStats:
        st = ReplayStats(); t0 = now
        queues: dict[str, deque] = defaultdict(deque)
        ready: list = []                      # heap of (-prio, pos, dev)
        queued_head: set[str] = set()
        blocked: set[str] = set()             # devices with a queue but no ready head (gap / dependency wait)
        debt = 0.0; cur = now
        seen = set()

        def admit(evs):
            nonlocal cur
            for ev in sorted(evs, key=lambda e: (e.device_id, e.seq)):
                if ev.event_id in seen: continue
                seen.add(ev.event_id)
                if ev.seq <= state.offsets.get(ev.device_id, 0): st.duplicate_suppressed += 1; continue
                if is_held(ev.device_id): st.held_quarantine += 1; continue
                if cur - ev.event_ts > self.sc.retention_s: st.expired_retention += 1; state.skip_to(ev.device_id, ev.seq); continue
                st.eligible += 1; st.eligible_ids.add(ev.event_id); queues[ev.device_id].append(ev); blocked.add(ev.device_id)

        def push_head(dev):
            q = queues.get(dev)
            if not q or dev in queued_head: blocked.discard(dev); return
            blocked.add(dev)
            ev = q[0]
            nxt = state.offsets.get(dev, 0) + 1
            if ev.seq > nxt:                       # gap: wait gap_timeout from event time, then declare unrecoverable
                if cur - ev.event_ts < self.sc.gap_timeout_s: return
                st.unrecoverable_gaps += ev.seq - nxt; state.skip_gap(dev, ev.seq - 1, ev.seq - nxt)
            if ev.deps and not all(state.offsets.get(d, 0) >= s for d, s in ev.deps): return   # causally NOT ready
            pr = priority(ev, cur, trust_score(dev), self.sc.deadline_s, self.sc.retention_s) if self.policy == "trust" else 0.0
            heapq.heappush(ready, (-pr, ev.pos, dev)); queued_head.add(dev); blocked.discard(dev)

        admit(events)
        for d in list(blocked): push_head(d)
        while True:
            if not ready:
                new = fetch_new()
                if new: admit(new)
                for d in list(blocked): push_head(d)
                if not ready:
                    # nothing causally ready: hand the remaining (recent) gap / dependency-blocked events to the live path
                    for d, q in queues.items():
                        while q:
                            ev = q.popleft(); state.apply(ev); st.handed_over += 1
                    break
            _, _, dev = heapq.heappop(ready); queued_head.discard(dev)
            ev = queues[dev].popleft()
            t_apply = cur + debt
            if t_apply - ev.event_ts > self.sc.event_ttl_s:
                st.expired_deadline += 1; state.skip_to(dev, ev.seq)
            else:
                r = state.apply(ev)
                if r == APPLIED:
                    st.applied += 1
                    if record_order: st.order.append((dev, ev.seq))
                    if on_apply: on_apply(ev, state)
                elif r == DUPLICATE: st.duplicate_suppressed += 1; st.eligible -= 1
                elif r == PENDING: st.blocked_dependency += 1
            debt += 1.0 / self.cc.replay_eps
            if debt >= 0.25:
                advance(debt); cur += debt; debt = 0.0
                admit(fetch_new())
            push_head(dev)
            for d in list(blocked): push_head(d)
        if debt > 0: advance(debt); cur += debt
        # anything still held back in state.pending is dependency-blocked / permanently gapped
        st.blocked_dependency += 0
        st.duration_s = cur - t0
        return st
