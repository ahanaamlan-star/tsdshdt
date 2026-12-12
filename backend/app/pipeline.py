"""Live system: durable ingress + trust + checkpoint manager + recovery orchestrator + health manager around a real,
separately running DT worker (process or container). Uses the same library code as the virtual-clock simulator."""
from __future__ import annotations
import json, math, os, threading, time
from collections import defaultdict, deque
from tsdshdt.config import Config, FEATURES, DESCRIPTIONS, to_dict
from tsdshdt.events import Event
from tsdshdt.ingress import Ingress
from tsdshdt.store import SqlEventLog
from tsdshdt.trust import TrustEngine, QuarantineManager
from tsdshdt.checkpoint import CheckpointManager
from tsdshdt.recovery import Orchestrator, RState
from tsdshdt.twin import DTState, APPLIED
from tsdshdt.anomaly import ThresholdDetector
from .common import HttpClient
from .runtime import make_runtime


class RemoteState(DTState):
    """Local mirror of the worker's offsets; apply/skip operations are executed on the real worker over HTTP."""
    def __init__(self, client: HttpClient, zones=None, naive=False):
        super().__init__(zones or {}, 0, 0, naive=naive); self.c = client
    def refresh(self):
        s, j = self.c.get("/offsets"); self.offsets = {k: int(v) for k, v in j["offsets"].items()}; self.skipped_gaps = j["skipped_gaps"]; self._pend = j["pending"]
    def apply(self, ev):
        s, j = self.c.post("/apply", ev.to_json() | {"pos": ev.pos})
        if s != 200: raise ConnectionError(f"worker apply failed {s}")
        self.offsets[ev.device_id] = j["offset"]; return j["status"]
    def skip_to(self, dev, seq): self.c.post(f"/skip_to?dev={dev}&seq={seq}"); self.offsets[dev] = max(self.offsets.get(dev, 0), seq)
    def skip_gap(self, dev, upto, n): self.c.post(f"/skip_gap?dev={dev}&upto={upto}&n={n}"); self.offsets[dev] = upto
    def skip_gaps(self, devices=None, now=None, timeout=0.0):
        q = f"?timeout={timeout}" + (f"&now={now}" if now is not None else "")
        s, j = self.c.post("/skip_gaps" + q); self.refresh(); return j["skipped"]
    def invariants(self): return self.c.get("/invariants")[1]["issues"]
    def pending_count(self): return self.c.get("/offsets")[1]["pending"]


class LiveSystem:
    def __init__(self, cfg: Config, data_dir: str, zones: dict, neighbours: dict, config_name="A5", runtime=None, auto_start_worker=True):
        self.cfg, self.zones, self.neigh = cfg, zones, neighbours
        self.data_dir = data_dir; os.makedirs(data_dir, exist_ok=True)
        self.name = config_name; self.f = dict(FEATURES[config_name])
        self.log = SqlEventLog(os.path.join(data_dir, "events.db"))
        self.ckpt = CheckpointManager(os.path.join(data_dir, "checkpoints"), cfg.sim.retain_checkpoints)
        self.ingress = Ingress(self.log, zones, cfg.trust)
        self.trust = TrustEngine(cfg.trust, neighbours); self.qm = QuarantineManager(cfg.trust)
        self.runtime = runtime or make_runtime()
        self.client = self.runtime.client
        self.lock = threading.RLock(); self.stop_evt = threading.Event()
        self.orch = Orchestrator(self.f, cfg, self)
        self.routing = False; self.ready = False
        self.recovering = False; self.cursor_pos = 0
        self.force_verify_fail = False; self.record_order = False; self.on_apply = None
        self.t0 = time.time(); self.timeline: deque = deque(maxlen=500); self.rec_buf = defaultdict(lambda: defaultdict(list))
        self.down_intervals: list[tuple[float, float]] = []; self.down_since = None; self.last_injection = None
        self.counts = defaultdict(int); self.rate_ema = 0.0; self._rate_t = time.time(); self._rate_n = 0
        self.telemetry: deque = deque(maxlen=300); self.det = ThresholdDetector(cfg.sim.theta_health, 2)
        self.degrade_level = 0; self.alerts: deque = deque(maxlen=100); self.trust_rows: dict = {}
        self.partitioned = False; self.pending_gt = None; self.recent_events: deque = deque(maxlen=200)
        self.live = dict(probe_period_s=1.0, probe_threshold=2, liveness_period_s=4.0, liveness_threshold=3)   # live demo probe timings
        self.threads: list[threading.Thread] = []
        self._cpu_prev = (time.time(), 0.0)
        if auto_start_worker: self.start_worker()

    # ---------------- time / env API ----------------
    @property
    def now(self): return time.time()
    def pay(self, dt): pass
    def advance(self, dt): pass
    def advance_replay(self, dt): pass
    def worker_state(self): return self._rs
    def is_held(self, d): return self.qm.is_held(d)
    def trust_score(self, d): return self.trust.score(d)

    def on_transition(self, tr):
        row = {"t": tr.t, "from": tr.frm, "to": tr.to, "trigger": tr.trigger, "decision": tr.decision}
        self.timeline.append(row)
        try: self.log.insert("transitions", run_id=len(self.orch.outcomes) + 1, t=tr.t, from_state=tr.frm, to_state=tr.to, trigger=tr.trigger, decision=tr.decision)
        except Exception: pass

    def worker_restart(self, wait_s=30.0):
        self.runtime.restart() if self.runtime.running() else self.runtime.start()
        self._wait_ready(wait_s)
        self.client.post("/config", {"zones": self.zones, "naive": not self.f["replay"]})
        self._rs = RemoteState(self.client, self.zones, naive=not self.f["replay"])

    def _wait_ready(self, wait_s):
        end = time.time() + wait_s
        while time.time() < end:
            try:
                if self.client.get("/ready")[0] == 200: return
            except Exception: pass
            time.sleep(0.1)
        raise TimeoutError("worker did not become ready")

    def start_worker(self):
        self.runtime.start(); self._wait_ready(30)
        self.client.post("/config", {"zones": self.zones, "naive": not self.f["replay"]})
        self._rs = RemoteState(self.client, self.zones, naive=not self.f["replay"])
        self.routing = True; self.ready = True; self.cursor_pos = self.log.last_pos()

    def worker_restore(self, snap, m):
        s, _ = self.client.post("/restore", {"snapshot": snap, "naive": not self.f["replay"]})
        self._rs.refresh()

    def begin_replay(self): self.cursor_pos = self.log.last_pos(); self._rs.refresh()
    def fetch_new(self):
        new = self.log.read_after({}, self.cursor_pos); self.cursor_pos = self.log.last_pos(); return new

    def set_routing(self, on):
        with self.lock:
            if on and self.f["replay"]:
                for ev in self.fetch_new(): self._dispatch(ev)
            elif on: self.cursor_pos = self.log.last_pos()
            self.routing = on; self.ready = on

    # ---------------- ingest path (MQTT thread or direct call) ----------------
    def on_event(self, raw: dict):
        try: ev = Event.from_json(raw)
        except Exception: self.counts["rejected_malformed"] += 1; return
        with self.lock:
            res = self.ingress.accept(ev, time.time())
            self.counts[res.status] += 1; self._rate_n += 1
            self.recent_events.append({"id": ev.event_id, "dev": ev.device_id, "seq": ev.seq, "status": res.status, "reasons": res.reasons, "v": ev.payload.get("v")})
            if res.status == "accepted" and self.routing and not self.recovering:
                self._dispatch(ev)
                if self.routing: self.cursor_pos = max(self.cursor_pos, ev.pos)

    def on_rec(self, dev: str, recs: dict):
        with self.lock:
            for tgt, sc in recs.items(): self.rec_buf[dev][tgt].append(float(sc))

    def _dispatch(self, ev: Event):
        if self.f["trust"] and self.qm.is_held(ev.device_id): self.counts["held_quarantine"] += 1; return
        try:
            self._rs.apply(ev); self.counts["applied_live"] += 1
        except Exception: self.counts["dispatch_failed"] += 1

    # ---------------- background loops ----------------
    def start_threads(self):
        for fn in (self._monitor_loop, self._checkpoint_loop, self._trust_loop, self._telemetry_loop):
            t = threading.Thread(target=fn, daemon=True); t.start(); self.threads.append(t)

    def stop(self):
        self.stop_evt.set()

    def _probe_params(self):
        return (self.live["probe_period_s"], self.live["probe_threshold"]) if self.f["micro"] else (self.live["liveness_period_s"], self.live["liveness_threshold"])

    def _monitor_loop(self):
        fails, first_fail = 0, None
        while not self.stop_evt.is_set():
            P, k = self._probe_params(); time.sleep(P)
            if self.recovering or self.partitioned and False: continue
            ok = self.client.alive("/health")
            if ok: fails, first_fail = 0, None; continue
            fails += 1; first_fail = first_fail or time.time()
            if fails >= k:
                self.recover_now(first_fail); fails, first_fail = 0, None

    def recover_now(self, first_fail=None, fault="crash"):
        with self.lock:
            if self.recovering: return None
            self.recovering = True
        try:
            t_inj = self.last_injection if self.last_injection and time.time() - self.last_injection < 120 else (first_fail or time.time())
            t_down = t_inj
            self.down_since = t_down
            out = self.orch.recover(fault, t_inj, t_down, time.time())
            if out.outcome == "RECOVERED": self.down_intervals.append((t_down, out.t_recovered)); self.down_since = None
            else: self.ready = False
            self.last_injection = None
            self._persist_outcome(out)
            return out
        finally:
            self.recovering = False

    def _persist_outcome(self, out):
        try:
            self.log.insert("recovery_runs", started=out.t_inject, ended=out.t_recovered if out.t_recovered == out.t_recovered else None, config=self.name, outcome=out.outcome,
                            summary={"mttr_s": out.mttr, "mttd_s": out.t_detect - out.t_inject, "ckpt": out.ckpt_version, "replay": out.replay.__dict__ | {"eligible_ids": None, "order": None} if out.replay else None, "issues": out.verify_issues})
        except Exception: pass

    def _checkpoint_loop(self):
        while not self.stop_evt.wait(self.cfg.sim.tau_chk_s):
            if self.f["ckpt"]: self.checkpoint_now()

    def checkpoint_now(self, urgent=False):
        if not self.f["ckpt"] or self.recovering or not self.ready: return None
        try:
            with self.lock:
                s, snap = self.client.get("/snapshot", timeout=5)
                if s != 200: return None
                meta = {"urgent": urgent, "trust": {d: round(self.trust.score(d), 3) for d in self.zones}, "held": sorted(self.qm.held), "config": self.name}
                m = self.ckpt.capture(snap, time.time(), meta)
            self.log.insert("checkpoints", created=m.created, path=m.path, sha256=m.sha256, size_bytes=m.size, capture_ms=m.capture_ms, restore_ms=0, valid=1, offsets=m.offsets, meta=m.meta)
            return m
        except Exception: return None

    def _trust_loop(self):
        W = self.cfg.trust.window_s
        while not self.stop_evt.wait(W * (2 if self.degrade_level >= 1 else 1)):    # level>=1: reduced non-critical analytics sampling
            self.trust_window()

    def trust_window(self):
        with self.lock:
            obs = self.ingress.drain_window()
            for j, tg in self.rec_buf.items():
                if j in obs:
                    for i, sc in tg.items(): obs[j].recs[i] = list(sc)
            self.rec_buf = defaultdict(lambda: defaultdict(list))
            t0 = time.perf_counter(); prev = set(self.qm.held)
            recs = self.trust.update(time.time(), obs); self.qm.evaluate(time.time(), recs)
            self.counts["trust_updates"] += 1; self.last_trust_ms = (time.perf_counter() - t0) * 1000
            self.trust_rows = recs
            for d in self.qm.held - prev: self.alerts.append({"t": time.time(), "kind": "QUARANTINE", "device": d, "reasons": recs[d].reasons})
            released = prev - self.qm.held
            if self.f["trust"] and released and self.ready and not self.recovering:
                for ev in self.log.read_after(self._rs.offsets, 0):
                    if ev.device_id in released: self._dispatch(ev)
            try:
                if self.degrade_level < 2:                                                     # level>=2 pauses low-priority analytics persistence
                    for d, r in list(recs.items())[:200]:
                        self.log.insert("trust_snapshots", t=r.t, device_id=d, td=r.td, tid=r.tid, tc=r.tc, teff=r.teff, decision_score=r.decision_score, reasons=r.reasons, evidence=r.evidence)
            except Exception: pass

    def release(self, dev: str):
        with self.lock:
            self.qm.release(dev, time.time())
            if self.ready and not self.recovering:
                for ev in self.log.read_after(self._rs.offsets, 0):
                    if ev.device_id == dev: self._dispatch(ev)

    def _telemetry_loop(self):
        last_cpu = (time.time(), None)
        while not self.stop_evt.wait(1.0):
            try:
                s, j = self.client.get("/runtime")
                cpu_s = j["cpu_s"]; now = time.time()
                prev_t, prev_c = last_cpu; frac = 0.0 if prev_c is None else min(1.0, max(0.0, (cpu_s - prev_c) / max(1e-3, now - prev_t)))
                last_cpu = (now, cpu_s); mem = min(1.0, j["rss_mb"] / 512.0)
                err = 0.0; net = 1.0
            except Exception:
                self.telemetry.append({"t": time.time(), "up": 0}); continue
            fired, h = self.det.step(frac, mem, err, net)
            u = max(frac, mem); sc = self.cfg.sim
            lvl = int(max(0, min(3, math.floor((u - sc.util_threshold) / sc.delta_u)))) if self.f["degrade"] else 0
            if lvl != self.degrade_level:
                self.alerts.append({"t": time.time(), "kind": "DEGRADATION", "level": lvl, "note": "non-critical analytics only; ingest/apply/checkpoint path untouched"}); self.degrade_level = lvl
            if fired and self.f["detect"] and not self.recovering:
                self.alerts.append({"t": time.time(), "kind": "ANOMALY", "health": h}); self.checkpoint_now(urgent=True)
            self.telemetry.append({"t": time.time(), "up": 1, "cpu": frac, "mem": mem, "health": h, "level": self.degrade_level})

    # ---------------- controls (allow-listed) ----------------
    def inject(self, kind: str, params: dict | None = None):
        params = params or {}
        self.log.insert("scenarios", t=time.time(), kind=kind, params=params, status="injected")
        if kind == "kill_worker":
            self.last_injection = time.time(); self.runtime.kill(); return {"ok": True, "note": "worker killed; detection is up to the health manager"}
        if kind == "restart_worker":
            self.runtime.restart(); self._wait_ready(30); self.client.post("/config", {"zones": self.zones, "naive": not self.f["replay"]}); self._rs = RemoteState(self.client, self.zones, naive=not self.f["replay"]); return {"ok": True, "note": "plain restart: state is empty until recovery runs"}
        if kind == "cpu_overload": return self.client.post("/stress", {"kind": "cpu", "seconds": min(20, float(params.get("seconds", 10))), "level": min(0.9, float(params.get("level", 0.9)))})[1]
        if kind == "memory_pressure": return self.client.post("/stress", {"kind": "memory", "seconds": min(20, float(params.get("seconds", 10))), "level": min(256, float(params.get("mb", 200)))})[1]
        if kind == "partition":
            self.partitioned = True; self.pause_ingest(True); secs = min(120.0, float(params.get("seconds", 15)))
            threading.Timer(secs, lambda: (self.pause_ingest(False), setattr(self, "partitioned", False))).start(); return {"ok": True, "seconds": secs}
        raise ValueError(f"unknown scenario {kind}")

    def pause_ingest(self, paused: bool):
        """Partition mechanism: the MQTT subscriber is disconnected from the broker; broker persistent sessions (QoS1, clean_session=false)
        queue messages and redeliver on reconnect. `self.mqtt` is set by main.py when MQTT is in use."""
        m = getattr(self, "mqtt", None)
        if m is not None: m.set_paused(paused)

    def set_config(self, name: str):
        if name not in FEATURES: raise ValueError(name)
        self.name = name; self.f.clear(); self.f.update(FEATURES[name]); self.orch.f = self.f

    # ---------------- status ----------------
    def availability(self):
        T = time.time() - self.t0
        down = sum(b - a for a, b in self.down_intervals) + ((time.time() - self.down_since) if self.down_since else 0.0)
        return 1.0 - down / T if T > 0 else float("nan")

    def status(self) -> dict:
        now = time.time()
        if now - self._rate_t >= 1.0:
            self.rate_ema = 0.7 * self.rate_ema + 0.3 * self._rate_n / (now - self._rate_t); self._rate_t = now; self._rate_n = 0
        try:
            alive = self.client.alive("/health"); st = self.client.get("/state")[1] if alive else None
        except Exception: alive, st = False, None
        applied = st["n_applied"] if st else None
        persisted = self.log.counts().get("ok", 0)
        return {"config": self.name, "config_desc": DESCRIPTIONS[self.name], "features": self.f, "state": self.orch.state.value, "routing": self.routing, "ready": self.ready,
                "worker_alive": alive, "runtime": self.runtime.kind, "recovering": self.recovering, "partitioned": self.partitioned,
                "events_per_s": round(self.rate_ema, 1), "persisted": persisted, "applied_in_worker": applied,
                "backlog": (persisted - applied) if applied is not None else None, "availability_measured": self.availability(),
                "uptime_s": now - self.t0, "degrade_level": self.degrade_level, "quarantined": sorted(self.qm.held), "checkpoints": len(self.ckpt.items),
                "counts": dict(self.counts), "recoveries": len(self.orch.outcomes), "last_trust_update_ms": getattr(self, "last_trust_ms", None),
                "thresholds_note": "theta_high/theta_low are demonstrator defaults, not calibrated (run experiments.calibrate)."}
