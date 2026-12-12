"""Sensor simulator service: deterministic (seeded) device streams published over MQTT (QoS 1), with an allow-listed control API.
Ground-truth labels are exposed ONLY through /groundtruth for the evaluator; the control plane never reads them."""
import argparse, copy, json, os, threading, time
import paho.mqtt.client as mqtt
import uvicorn
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
from tsdshdt.config import load_config
from tsdshdt.simulator.workload import generate

app = FastAPI(title="TSD-SHDT sensor simulator")
ST = {"wl": None, "idx": 0, "epoch0": 0.0, "t_base": 0.0, "seqs": {}, "latest": {}, "gen": 0, "lock": threading.RLock(), "cfg": None, "seed": 1, "mode": "none", "published": 0, "intervals": {}}


class Control(BaseModel):
    mode: str; fraction: float = Field(0.2, ge=0, le=0.4); intensity: float = Field(6.0, ge=0.5, le=12)
    dup_rate: float = Field(0.01, ge=0, le=0.3); delay_rate: float = Field(0.01, ge=0, le=0.3)


def regen(mode, fraction=0.2, intensity=6.0, dup=0.01, delay=0.01, t_now=0.0, cont=False):
    cfg = copy.deepcopy(ST["cfg"]); sc = cfg.sim; sc.duration_s = 300.0   # short horizon keeps /control fast; the loop auto-continues
    sc.attack = "none" if mode in ("normal", "none") else mode; sc.attack_frac, sc.attack_intensity = fraction, intensity
    sc.attack_start_s = 0.0 if cont else 2.0; sc.dup_rate, sc.delay_rate = dup, delay; sc.scenario = "none"
    if not cont: ST["gen"] += 1
    ST["params"] = (mode, fraction, intensity, dup, delay)
    wl = generate(ST["seed"] + 1000 * ST["gen"], cfg, t0=t_now, seq0=dict(ST["seqs"]))
    with ST["lock"]:
        # keep earlier intervals (history) and add the new ones
        if not cont:
            for d, iv in wl.gt.intervals.items(): ST["intervals"].setdefault(d, []).extend(iv)
        ST["wl"], ST["idx"], ST["t_base"], ST["mode"] = wl, 0, t_now, sc.attack


@app.post("/control")
def control(c: Control):
    if c.mode not in {"normal", "none", "single", "collusion", "badmouth", "onoff", "highcompromised", "replay", "poison"}: raise HTTPException(400, "unknown mode")
    regen(c.mode, c.fraction, c.intensity, c.dup_rate, c.delay_rate, time.time() - ST["epoch0"])
    return {"mode": ST["mode"], "attackers": len(ST["wl"].attackers)}


@app.get("/status")
def status(): return {"mode": ST["mode"], "published": ST["published"], "devices": len(ST["wl"].devices) if ST["wl"] else 0, "seed": ST["seed"], "uptime_s": time.time() - ST["epoch0"]}


@app.get("/groundtruth")
def gt():
    e0 = ST["epoch0"]
    return {"intervals": {d: [[a + e0, min(b + e0, 4e9), l] for a, b, l in iv] for d, iv in ST["intervals"].items()}, "epoch0": e0, "mode": ST["mode"]}


def publish_loop(host, port, speed=1.0):
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="tsd-sensor-sim", clean_session=False)
    c.max_inflight_messages_set(500); c.max_queued_messages_set(0)
    c.connect_async(host, port, 30); c.loop_start()
    last_rec = 0.0
    while True:
        start = time.time()
        with ST["lock"]:
            wl, idx = ST["wl"], ST["idx"]
            evs = wl.events_by_sec[idx] if wl and idx < len(wl.events_by_sec) else []
            ST["idx"] = idx + 1
            need_regen = wl is not None and idx >= int(ST["cfg"].sim.duration_s) - 1 and idx >= 299
        if need_regen: regen(*ST["params"], t_now=time.time() - ST["epoch0"], cont=True)
        for ev in evs:
            e = copy.copy(ev); e.event_ts = ev.event_ts + ST["epoch0"]
            ST["seqs"][e.device_id] = max(ST["seqs"].get(e.device_id, 0), e.seq); ST["latest"][e.device_id] = float(e.payload["v"])
            c.publish(f"tsd/telemetry/{e.device_id}", json.dumps(e.to_json()), qos=1); ST["published"] += 1
        if time.time() - last_rec >= 5.0 and wl:
            last_rec = time.time(); t = last_rec - ST["epoch0"]
            for j in wl.devices:
                vj = ST["latest"].get(j)
                if vj is None: continue
                recs = {i: wl.recommend(j, i, vj, ST["latest"][i], t) for i in wl.neighbours[j] if i in ST["latest"]}
                if recs: c.publish(f"tsd/rec/{j}", json.dumps(recs), qos=1)
        time.sleep(max(0.0, 1.0 / speed - (time.time() - start)))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--mqtt-host", default=os.environ.get("TSD_MQTT_HOST", "127.0.0.1")); ap.add_argument("--mqtt-port", type=int, default=int(os.environ.get("TSD_MQTT_PORT", "1883")))
    ap.add_argument("--port", type=int, default=9300); ap.add_argument("--seed", type=int, default=int(os.environ.get("TSD_SEED", "1")))
    ap.add_argument("--duration", type=float, default=3600.0); ap.add_argument("--config", default=os.environ.get("TSD_CONFIG"))
    a = ap.parse_args()
    cfg = load_config(a.config); cfg.sim.duration_s = a.duration; ST.update(cfg=cfg, seed=a.seed, epoch0=time.time())
    regen("none", t_now=0.0)
    threading.Thread(target=publish_loop, args=(a.mqtt_host, a.mqtt_port), daemon=True).start()
    uvicorn.run(app, host="0.0.0.0", port=a.port, log_level="warning")
