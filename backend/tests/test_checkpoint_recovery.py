import os
from tsdshdt.config import FEATURES
from tsdshdt.checkpoint import CheckpointManager
from tsdshdt.events import make_event
from tsdshdt.twin import DTState
from tsdshdt.recovery import Orchestrator, RState, ALLOWED
from tsdshdt.sim import run_one, World
from tsdshdt.simulator.workload import generate


def filled_state(n=50):
    st = DTState({"d1": "z0"}, 20, 4)
    for s in range(1, n + 1):
        e = make_event("d1", s, float(s), {"v": float(s), "rt": 40.0, "er": 0.0, "nw": 0.97}); e.pos = s; st.apply(e)
    return st


def test_checkpoint_roundtrip_and_checksum(tmp_path):
    cm = CheckpointManager(str(tmp_path)); st = filled_state()
    m = cm.capture(st.snapshot(), 10.0, {"k": 1})
    snap, ms = cm.load_valid(m); st2 = DTState.from_snapshot(snap)
    assert st2.state_hash() == st.state_hash() and m.size > 0 and ms >= 0


def test_corrupted_checkpoint_detected_and_falls_back_to_previous(tmp_path):
    cm = CheckpointManager(str(tmp_path)); st = filled_state(10)
    m1 = cm.capture(st.snapshot(), 1.0)
    e = make_event("d1", 11, 11.0, {"v": 1.0, "rt": 40.0, "er": 0.0, "nw": 0.97}); e.pos = 11; st.apply(e)
    m2 = cm.capture(st.snapshot(), 2.0)
    cm.corrupt(m2)
    fb = []; m, snap, _ = cm.latest_valid(fb)
    assert m.version == m1.version and fb and fb[0]["version"] == m2.version and DTState.from_snapshot(snap).offsets["d1"] == 10


def test_all_checkpoints_corrupt_returns_none(tmp_path):
    cm = CheckpointManager(str(tmp_path)); cm.capture(filled_state(5).snapshot(), 1.0); cm.corrupt(cm.items[0])
    assert cm.latest_valid()[0] is None


def test_retention_prunes_old_checkpoints(tmp_path):
    cm = CheckpointManager(str(tmp_path), retain=2)
    for i in range(5): cm.capture(filled_state(5).snapshot(), float(i))
    assert len(cm.items) == 2 and len(os.listdir(tmp_path)) == 2


def test_recovery_after_worker_kill_restores_complete_state(cfg):
    cfg.sim.scenario = "crash_only"; cfg.sim.attack = "none"
    for name in ("A2", "A3", "A4", "A5"):
        r = run_one(cfg, 4, name)
        assert r["final_state"] == "RECOVERED" and r["n_outages"] == 3
        assert r["benign_loss_rate"] < 0.01 and r["replay_success_rate"] > 0.95, name


def test_restart_only_baseline_loses_state(cfg):
    cfg.sim.scenario = "crash_only"; cfg.sim.attack = "none"
    r0, r2 = run_one(cfg, 4, "A0"), run_one(cfg, 4, "A2")
    assert r0["benign_loss_rate"] > 0.3 > r2["benign_loss_rate"]


def test_state_machine_logs_every_transition_in_order(cfg):
    cfg.sim.scenario = "crash_only"
    r = run_one(cfg, 5, "A5", keep_trace=True); w = r["_world"]
    seq = [t.to for t in w.orch.transitions[:7]]
    assert seq == ["SUSPECTED", "ISOLATING", "CHECKPOINT_SELECT", "RESTORING", "REPLAYING", "VERIFYING", "RECOVERED"]
    assert all(t.trigger and t.decision for t in w.orch.transitions)


def test_illegal_transition_rejected(cfg):
    class E: now = 0.0
    o = Orchestrator(FEATURES["A5"], cfg, E())
    try: o.to(RState.RESTORING, "x"); assert False
    except RuntimeError: pass


def test_verification_failure_blocks_promotion_and_shows_failed(cfg):
    cfg.sim.scenario = "crash_only"
    r = run_one(cfg, 6, "A5", keep_trace=False, world_hook=lambda w: setattr(w, "force_verify_fail", True))
    assert r["final_state"] == "FAILED" and r["n_failed_recoveries"] >= 1 and r["availability"] < 0.9


def test_corrupted_latest_checkpoint_does_not_break_recovery(cfg):
    cfg.sim.scenario = "crash_only"
    def hook(w):
        orig = w._checkpoint
        def wrapped(urgent=False):
            orig(urgent)
            if w.ckpt.version % 2 == 0: w.ckpt.corrupt(w.ckpt.items[-1])
        w._checkpoint = wrapped
    r = run_one(cfg, 7, "A2", world_hook=hook)
    assert r["final_state"] == "RECOVERED" and r["benign_loss_rate"] < 0.01
