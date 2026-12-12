"""Integration: real MQTT broker (amqtt fallback or Mosquitto if TSD_TEST_BROKER_PORT is set), real sensor simulator process,
real worker process, real checkpoint files, real SQLite log.  Run: pytest -m integration"""
import os, subprocess, sys, time, json
import pytest
from tsdshdt.config import load_config
from app.pipeline import LiveSystem
from app.runtime import ProcessRuntime
from app.mqtt_ingress import MqttIngress

pytestmark = pytest.mark.integration
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def spawn(args, env=None):
    e = dict(os.environ, PYTHONPATH=ROOT, **(env or {}))
    return subprocess.Popen([sys.executable, "-m"] + args, cwd=ROOT, env=e, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def wait(cond, timeout=30, step=0.3):
    t = time.time()
    while time.time() - t < timeout:
        if cond(): return True
        time.sleep(step)
    return False


def test_end_to_end_mqtt_kill_restore_replay(tmp_path):
    bport, sport = 18851, 19351
    procs = [spawn(["app.broker", "--port", str(bport)])]; time.sleep(2.5)
    try:
        procs.append(spawn(["app.simulator", "--port", str(sport), "--mqtt-port", str(bport), "--seed", "11"]))
        cfg = load_config(); cfg.sim.tau_chk_s = 4.0
        devs = [f"d{i:04d}" for i in range(cfg.sim.n_devices)]; zones = {d: f"z{i // cfg.sim.zone_size}" for i, d in enumerate(devs)}
        nb = {d: [e for e in devs if zones[e] == zones[d] and e != d] for d in devs}
        s = LiveSystem(cfg, str(tmp_path), zones, nb, "A2", ProcessRuntime(port=19451)); s.live.update(probe_period_s=0.3, probe_threshold=2)
        m = MqttIngress(s, "127.0.0.1", bport); assert m.start(10); s.start_threads()
        assert wait(lambda: s.log.counts().get("ok", 0) > 150, 30), "telemetry did not flow broker->ingress->log"
        assert wait(lambda: len(s.ckpt.items) >= 1, 15)
        s.inject("kill_worker")
        assert wait(lambda: s.orch.outcomes and s.orch.outcomes[-1].outcome == "RECOVERED", 40)
        time.sleep(2.0)
        out = s.orch.outcomes[-1]
        assert out.replay and out.replay.applied > 0 and out.replay.success_rate > 0.9
        ok = s.log.counts()["ok"]; applied = s.client.get("/state")[1]["n_applied"]
        assert ok - applied <= 2 * len(devs)                  # caught up with the durable log (tail still in flight)
        # network partition: ingress disconnected from the broker; system keeps running, no crash, evidence of gap or redelivery
        n0 = s.log.counts()["ok"]; s.inject("partition", {"seconds": 5}); time.sleep(8)
        assert wait(lambda: s.log.counts()["ok"] > n0 + 10, 20)
        assert s.status()["state"] in ("NORMAL", "RECOVERED")
    finally:
        try: s.stop(); s.runtime.kill(); m.stop()
        except Exception: pass
        for p in procs: p.kill()
