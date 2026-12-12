"""API + live-system tests using a REAL worker process (no MQTT). Fast (~10 s)."""
import os, random, time, threading
import pytest
from fastapi.testclient import TestClient
from tsdshdt.config import load_config
from tsdshdt.events import make_event
from app.pipeline import LiveSystem
from app.runtime import ProcessRuntime, DockerRuntime, ALLOWED_CONTAINERS
from app.main import create_app, ctx


def mk(tmp_path, port, name="A5"):
    cfg = load_config(); cfg.sim.n_devices = 16; cfg.sim.zone_size = 8; cfg.sim.tau_chk_s = 3.0
    devs = [f"d{i:04d}" for i in range(16)]; zones = {d: f"z{i // 8}" for i, d in enumerate(devs)}
    nb = {d: [e for e in devs if zones[e] == zones[d] and e != d] for d in devs}
    s = LiveSystem(cfg, str(tmp_path), zones, nb, name, ProcessRuntime(port=port))
    s.live.update(probe_period_s=0.3, probe_threshold=2)
    s.start_threads(); return s, devs


def feed(s, devs, seqs, n, t0=None):
    t0 = t0 or time.time()
    for _ in range(n):
        for d in devs:
            seqs[d] = seqs.get(d, 0) + 1
            e = make_event(d, seqs[d], time.time(), {"v": 20.0 + random.random() * 0.2, "rt": 40.0, "er": 0.0, "nw": 0.97})
            s.on_event(e.to_json())


@pytest.fixture
def system(tmp_path):
    s, devs = mk(tmp_path, 19201); yield s, devs
    s.stop(); s.runtime.kill()


def test_api_smoke_endpoints(system):
    s, devs = system; ctx["sys"] = s
    with TestClient(create_app(s)) as c:
        feed(s, devs, {}, 5)
        assert c.get("/api/health").json()["status"] == "ok"
        st = c.get("/api/status").json(); assert st["state"] == "NORMAL" and st["persisted"] >= 80
        assert len(c.get("/api/devices").json()) == 16 and c.get("/api/trust/thresholds").json()["theta_low"] == 0.4
        assert "demonstrator" in c.get("/api/trust/thresholds").json()["label"]
        assert c.get("/api/dt/state").json()["n_applied"] >= 80
        assert len(c.get("/api/configs").json()) == 6
        assert c.post("/api/scenarios", json={"kind": "rm -rf /"}).status_code == 400       # allow-list only
        assert c.post("/api/scenarios", json={"kind": "kill_worker", "seconds": 5000}).status_code == 422
        assert c.post("/api/config", json={"name": "A9"}).status_code == 400
        assert c.get("/api/export/config").status_code == 200 and c.get("/api/export/nope").status_code == 404
        assert c.get("/api/export/events.jsonl").text.count("\n") >= 80
        assert c.post("/api/checkpoint").status_code == 200 and len(c.get("/api/checkpoints").json()) >= 1
        assert c.get("/api/results/file", params={"path": "../../etc/passwd"}).status_code == 404


def test_kill_worker_recovers_exactly_once_and_service_returns(system):
    s, devs = system; seqs = {}
    s.set_config("A3"); feed(s, devs, seqs, 5); s.checkpoint_now(); feed(s, devs, seqs, 3)
    s.inject("kill_worker")
    feed(s, devs, seqs, 4)                                     # ingress keeps persisting while worker is down
    t0 = time.time()
    while not s.orch.outcomes and time.time() - t0 < 30: feed(s, devs, seqs, 1); time.sleep(0.3)
    assert s.orch.outcomes and s.orch.outcomes[-1].outcome == "RECOVERED"
    time.sleep(1.0)
    st = s.client.get("/state")[1]
    assert st["n_applied"] == s.log.counts()["ok"]            # every durable event applied exactly once
    out = s.orch.outcomes[-1]; assert out.replay.applied > 0 and out.mttr < 20
    assert s.status()["state"] in ("RECOVERED", "NORMAL") and s.availability() < 1.0


def test_durable_events_persist_while_worker_is_stopped(system):
    s, devs = system; seqs = {}
    s.recovering = True                                       # hold the health manager off so the worker stays down
    s.runtime.kill(); before = s.log.counts().get("ok", 0)
    feed(s, devs, seqs, 3)
    assert s.log.counts()["ok"] == before + 48        # 16 devices x 3 events persisted although the worker process is dead
    s.recovering = False


def test_docker_runtime_allowlist_enforced():
    assert ALLOWED_CONTAINERS == {"tsd-dt-worker"}
    with pytest.raises(ValueError): DockerRuntime(container="postgres")
    d = DockerRuntime()
    with pytest.raises(PermissionError): d._api("exec")
    with pytest.raises(PermissionError): d._api("rm")


def test_cpu_overload_bounded_and_degradation_keeps_applying(system):
    s, devs = system; seqs = {}
    r = s.inject("cpu_overload", {"seconds": 999, "level": 5})
    assert r["seconds"] <= 20                                  # bounded
    for _ in range(6): feed(s, devs, seqs, 1); time.sleep(0.5)
    assert s.client.get("/state")[1]["n_applied"] >= 16 * 6 - 16   # safety-critical apply path not degraded
