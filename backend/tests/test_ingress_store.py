import os, tempfile
from tsdshdt.config import TrustCfg
from tsdshdt.events import make_event, Event, payload_hash
from tsdshdt.ingress import Ingress
from tsdshdt.store import MemoryEventLog, SqlEventLog

P = lambda v=20.0: {"v": v, "rt": 40.0, "er": 0.0, "nw": 0.97}


def test_event_persisted_durably_before_ack(tmp_path):
    path = str(tmp_path / "e.db"); log = SqlEventLog(path); ing = Ingress(log, {"d1": "z0"}, TrustCfg())
    r = ing.accept(make_event("d1", 1, 1.0, P()), 1.0)
    assert r.acked and r.status == "accepted"
    log2 = SqlEventLog(path)                          # a brand new connection (== process restart) sees the committed event
    assert log2.get("d1:1") is not None and log2.counts()["ok"] == 1


def test_validation_corruption_duplicates():
    log = MemoryEventLog(); ing = Ingress(log, {"d1": "z0"}, TrustCfg())
    bad = make_event("d1", 1, 1.0, P()); bad.payload["v"] = 99.0       # payload altered after hashing
    assert ing.accept(bad, 1.0).status == "corrupted" and log.counts().get("corrupted") == 1
    assert ing.accept(make_event("d1", 1, 1.0, {"v": 1}), 1.0).status == "rejected"      # schema
    e = make_event("d1", 2, 2.0, P()); assert ing.accept(e, 2.0).acked
    assert ing.accept(make_event("d1", 2, 2.0, P()), 2.1).status == "duplicate"
    forged = make_event("d1", 2, 2.0, P(30.0)); r = ing.accept(forged, 2.2)
    assert r.status == "id_conflict" and "ID_CONFLICT" in r.reasons


def test_stale_replay_flagged():
    log = MemoryEventLog(); ing = Ingress(log, {"d1": "z0"}, TrustCfg())
    for s in range(1, 30): ing.accept(make_event("d1", s, float(s), P()), float(s))
    r = ing.accept(make_event("d1", 3, 3.0, P()), 31.0)
    assert "STALE_REPLAY" in r.reasons


def test_seq_gap_detected_and_log_continues():
    log = MemoryEventLog(); ing = Ingress(log, {"d1": "z0"}, TrustCfg())
    ing.accept(make_event("d1", 1, 1.0, P()), 1.0)
    r = ing.accept(make_event("d1", 5, 5.0, P()), 5.0)
    assert "SEQ_GAP" in r.reasons and r.acked


def test_events_persist_while_worker_is_stopped_sim(cfg):
    from tsdshdt.sim import run_one
    cfg.sim.scenario = "crash_only"
    r = run_one(cfg, 3, "A2")
    assert r["persisted_events"] >= r["generated_events"] * 0.99           # ingress kept persisting through 3 outages
    assert r["never_persisted_benign"] == 0
