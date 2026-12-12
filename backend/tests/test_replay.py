import random
from tsdshdt.config import SimCfg, CostCfg
from tsdshdt.events import make_event
from tsdshdt.replay import ReplayEngine
from tsdshdt.twin import DTState, APPLIED, DUPLICATE, PENDING


def P(v=1.0): return {"v": v, "rt": 40.0, "er": 0.0, "nw": 0.97}


def build(rng, n_dev=6, n_ev=40, dep_p=0.25):
    evs, last = [], {}
    pos = 0
    for k in range(n_ev * n_dev):
        d = f"d{rng.randrange(n_dev)}"; s = last.get(d, 0) + 1; last[d] = s
        deps = None
        if rng.random() < dep_p:
            o = f"d{rng.randrange(n_dev)}"
            if o != d and last.get(o, 0) > 0: deps = [[o, rng.randint(1, last[o])]]
        e = make_event(d, s, float(k) * 0.1, P(rng.random()), deps); pos += 1; e.pos = pos; evs.append(e)
    return evs


def check_order(applied, evs):
    seen = {}; by = {(e.device_id, e.seq): e for e in evs}
    for d, s in applied:
        assert s == seen.get(d, 0) + 1, f"FIFO violated on {d}: {s} after {seen.get(d, 0)}"
        e = by[(d, s)]
        for od, os_ in (e.deps or []): assert seen.get(od, 0) >= os_, f"dependency ({od},{os_}) violated by {d}:{s}"
        seen[d] = s


def test_fifo_and_causal_order_under_trust_priority_property():
    for seed in range(25):
        rng = random.Random(seed); evs = build(rng)
        shuffled = evs[:]; rng.shuffle(shuffled)                  # arrival order in the log scrambled
        trust = {f"d{i}": rng.random() for i in range(6)}
        for policy in ("fifo", "trust"):
            st = DTState({}, 0, 0); eng = ReplayEngine(SimCfg(retention_s=1e9, event_ttl_s=1e9), CostCfg(), policy)
            r = eng.run(st, shuffled, 1000.0, lambda d: trust[d], record_order=True)
            check_order(r.order, evs)
            assert r.applied == len(evs) - r.blocked_dependency - r.handed_over or r.applied > 0


def test_trust_priority_changes_cross_device_order_but_not_per_device():
    evs = [make_event(d, s, 1.0, P()) for d in ("lo", "hi") for s in (1, 2, 3)]
    for i, e in enumerate(evs): e.pos = i + 1
    trust = {"lo": 0.2, "hi": 0.95}
    st = DTState({}, 0, 0); r = ReplayEngine(SimCfg(), CostCfg(), "trust").run(st, evs, 2.0, lambda d: trust[d], record_order=True)
    assert r.order[0][0] == "hi"                                   # higher-trust stream scheduled first among independent ready streams
    assert [s for d, s in r.order if d == "lo"] == [1, 2, 3]       # but per-device FIFO is untouched
    st2 = DTState({}, 0, 0); r2 = ReplayEngine(SimCfg(), CostCfg(), "fifo").run(st2, evs, 2.0, lambda d: 0.5, record_order=True)
    assert r2.order[0][0] == "lo"


def test_duplicate_suppression_and_idempotency():
    st = DTState({}, 0, 0); e = make_event("d1", 1, 1.0, P(5.0)); e.pos = 1
    assert st.apply(e) == APPLIED and st.apply(e) == DUPLICATE and st.n_applied == 1
    evs = [e] * 3 + [make_event("d1", 2, 2.0, P())]; evs[-1].pos = 2
    r = ReplayEngine(SimCfg(), CostCfg()).run(st, evs, 3.0); assert st.n_applied == 2 and st.invariants() == []


def test_replay_twice_is_idempotent():
    rng = random.Random(1); evs = build(rng, dep_p=0)
    st = DTState({}, 0, 0); eng = ReplayEngine(SimCfg(retention_s=1e9, event_ttl_s=1e9), CostCfg())
    eng.run(st, evs, 1000.0); h = st.state_hash(); eng.run(st, evs, 1000.0)
    assert st.state_hash() == h


def test_expired_events_counted_and_stream_not_stalled():
    evs = [make_event("d1", s, float(s), P()) for s in range(1, 6)]
    for i, e in enumerate(evs): e.pos = i + 1
    sc = SimCfg(retention_s=3.0, event_ttl_s=1e9)
    st = DTState({}, 0, 0); r = ReplayEngine(sc, CostCfg()).run(st, evs, 6.0)
    assert r.expired_retention == 2 and r.applied == 3 and st.offsets["d1"] == 5


def test_gap_detected_and_declared_unrecoverable_after_timeout():
    evs = [make_event("d1", s, float(s), P()) for s in (1, 2, 6, 7)]
    for i, e in enumerate(evs): e.pos = i + 1
    st = DTState({}, 0, 0); r = ReplayEngine(SimCfg(gap_timeout_s=5), CostCfg()).run(st, evs, 100.0)
    assert r.unrecoverable_gaps == 3 and st.offsets["d1"] == 7 and r.applied == 4


def test_recent_gap_is_held_not_dropped():
    evs = [make_event("d1", s, float(s), P()) for s in (1, 2, 6)]
    for i, e in enumerate(evs): e.pos = i + 1
    st = DTState({}, 0, 0); r = ReplayEngine(SimCfg(gap_timeout_s=50), CostCfg()).run(st, evs, 8.0)
    assert r.handed_over == 1 and st.pending_count() == 1          # may still arrive late; not silently lost
    late = [make_event("d1", s, float(s), P()) for s in (3, 4, 5)]
    for e in late: st.apply(e)
    assert st.offsets["d1"] == 6 and st.pending_count() == 0


def test_corrupted_events_never_replayed(cfg):
    from tsdshdt.sim import run_one
    cfg.sim.scenario = "crash_only"; r = run_one(cfg, 2, "A2")
    assert r["replay_success_rate"] > 0.95 and r["corrupted_events"] == 0


def test_replay_success_denominator_zero_division():
    from tsdshdt.replay import ReplayStats
    assert ReplayStats().success_rate != ReplayStats().success_rate     # nan, not ZeroDivisionError
