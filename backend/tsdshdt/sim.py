"""Virtual-clock harness. Drives the REAL library components (ingress, durable log, trust engine, quarantine,
checkpoint manager with real checksummed files, replay engine, recovery state machine) on a deterministic workload.
Only the *time costs* of container restart/probes/restore/replay are modelled (see CostCfg); everything else executes."""
from __future__ import annotations
import copy, math, os, tempfile, time, shutil
from collections import defaultdict, deque
import numpy as np
from .config import Config, FEATURES
from .events import Event
from .ingress import Ingress
from .store import MemoryEventLog
from .trust import TrustEngine, QuarantineManager
from .twin import DTState, APPLIED
from .checkpoint import CheckpointManager
from .recovery import Orchestrator, RState
from .anomaly import ThresholdDetector, prf
from .energy import EnergyMeter
from .simulator.workload import generate, Workload
from .evaluator.groundtruth import COMPROMISED, REPLAYER, RECOMMENDER, BENIGN


class SimWorker:
    def __init__(self, env): self.env, self.state, self.alive = env, None, False
    def fresh(self):
        c = self.env.cfg.sim
        self.state = DTState(self.env.wl.zones, c.checkpoint_task_records, c.checkpoint_task_dims, naive=not self.env.f["replay"])
        self.state.applied_ids = set(); self.alive = True
    def kill(self): self.alive, self.state = False, None


class World:
    def __init__(self, cfg: Config, wl: Workload, name: str, workdir: str):
        self.cfg, self.wl, self.name, self.f = cfg, wl, name, FEATURES[name]
        sc = cfg.sim
        self.now = 0.0
        self.log = MemoryEventLog()
        self.ingress = Ingress(self.log, wl.zones, cfg.trust)
        self.trust = TrustEngine(cfg.trust, wl.neighbours)
        self.qm = QuarantineManager(cfg.trust)
        self.ckpt = CheckpointManager(os.path.join(workdir, name), sc.retain_checkpoints)
        self.worker = SimWorker(self); self.worker.fresh()
        self.orch = Orchestrator(self.f, cfg, self)
        self.routing, self.in_recovery, self.down_since = True, False, None
        self.sec = 0; self.next_trust = cfg.trust.window_s; self.next_chk = sc.tau_chk_s
        self.cursor = 0; self.latest_v: dict[str, tuple[float, float]] = {}
        self.partitions: list[tuple[float, float]] = []; self.pubbuf = defaultdict(lambda: deque(maxlen=sc.publisher_buffer_events))
        self.partition_flushed = set(); self.lost_partition = 0
        self.lin_snap: dict[int, set] = {}
        self.downtimes: list[tuple[float, float]] = []
        self.force_verify_fail = False; self.record_order = False; self.on_apply = None; self.on_trans_cb = None
        self.det = ThresholdDetector(sc.theta_health, 2); self.pressure_active = False
        self.det_alarms: list[float] = []; self.false_alarms = 0
        self.conf = defaultdict(int); self.quarantined_ever: set = set(); self.first_held: dict[str, float] = {}
        self.trust_ms: list[float] = []; self.replay_wall: list[tuple[int, float]] = []; self.held_count = 0
        self.degrade_level_max = 0; self.urgent_ckpts = 0; self.trace: list = []
        self.keep_trace = False
        self.arrived: set = set()      # event ids that reached the network edge before the run ended

    # ---- env API used by Orchestrator --------------------------------------------------------
    def pay(self, dt): self.advance(dt)
    def worker_state(self): return self.worker.state
    def worker_restart(self): self.worker.fresh()
    def worker_restore(self, snap, m):
        c = self.cfg.sim
        self.worker.state = DTState.from_snapshot(snap, naive=not self.f["replay"]); self.worker.alive = True
        self.worker.state.applied_ids = set(self.lin_snap.get(m.version, set()))
    def is_held(self, d): return self.qm.is_held(d)
    def trust_score(self, d): return self.trust.score(d)
    def begin_replay(self): self.cursor = len(self.log.order)
    def fetch_new(self):
        new = [e for e in self.log.order[self.cursor:] if self.log.by_id[e.event_id][1] == "ok"]
        self.cursor = len(self.log.order); return new
    def advance_replay(self, dt): self.advance(dt)
    def on_transition(self, tr):
        if self.on_trans_cb: self.on_trans_cb(tr)
    def set_routing(self, on: bool):
        self.routing = on
        if on:
            if self.f["replay"] and self.worker.state is not None:
                for ev in self.fetch_new(): self._dispatch(ev)
            else: self.cursor = len(self.log.order)

    # ---- time ----------------------------------------------------------------------------------
    def advance(self, dt: float):
        target = self.now + dt
        while self.sec + 1 <= target + 1e-9 and self.sec < len(self.wl.events_by_sec):
            self.now = max(self.now, float(self.sec + 1)); self._tick(self.sec); self.sec += 1
        self.now = target

    def _in_partition(self, t): return any(a <= t < b for a, b in self.partitions)

    def _tick(self, s: int):
        now = self.now
        for (a, b) in self.partitions:             # partition healed: QoS1 persistent sessions redeliver
            if now >= b and (a, b) not in self.partition_flushed:
                self.partition_flushed.add((a, b))
                for d in sorted(self.pubbuf):
                    for ev in self.pubbuf[d]: self._ingest(copy.copy(ev))
                self.pubbuf.clear()
        for ev0 in self.wl.events_by_sec[s]:
            ev = copy.copy(ev0); self.arrived.add(ev.event_id)
            if self._in_partition(now):
                buf = self.pubbuf[ev.device_id]
                if len(buf) == buf.maxlen: self.lost_partition += 1
                buf.append(ev); continue
            self._ingest(ev)
        # runtime telemetry for the anomaly detector (observe-only unless A5)
        if self.worker.alive and not self.pressure_active and s < len(self.wl.telemetry):
            cpu, mem, err, net = self.wl.telemetry[s]
            fired, h = self.det.step(cpu, mem, err, net)
            if fired: self.false_alarms += 1
        if now >= self.next_trust - 1e-9: self._trust_window(); self.next_trust += self.cfg.trust.window_s
        if self.f["ckpt"] and not self.in_recovery and self.worker.alive and self.routing and now >= self.next_chk - 1e-9:
            self._checkpoint(); self.next_chk = now + self.cfg.sim.tau_chk_s
        st = self.worker.state
        if st is not None and st.pending and self.f["replay"] and not self.in_recovery:
            st.skip_gaps(now=now, timeout=self.cfg.sim.gap_timeout_s)
        if self.keep_trace and s % 5 == 0: self.trace.append({"t": now, "backlog": self.log.last_pos() - (self.worker.state.n_applied if self.worker.state else 0)})

    def _ingest(self, ev: Event):
        res = self.ingress.accept(ev, self.now)
        self.latest_v[ev.device_id] = (float(ev.payload["v"]), self.now)
        if res.status == "accepted" and not self.in_recovery and self.routing and self.worker.alive:
            self._dispatch(ev)
        if not self.in_recovery and self.routing and self.worker.alive: self.cursor = len(self.log.order)

    def _dispatch(self, ev: Event):
        if self.f["trust"] and self.qm.is_held(ev.device_id): self.held_count += 1; return
        if self.worker.state is not None: self.worker.state.apply(ev)

    def _trust_window(self):
        t0 = time.perf_counter()
        obs = self.ingress.drain_window()
        for j in self.wl.devices:
            vj = self.latest_v.get(j)
            if not vj or self.now - vj[1] > 10.0: continue
            for i in self.wl.neighbours[j]:
                vi = self.latest_v.get(i)
                if not vi or self.now - vi[1] > 10.0: continue
                obs[j].recs.setdefault(i, []).append(self.wl.recommend(j, i, vj[0], vi[0], self.now))
        prev_held = set(self.qm.held)
        recs = self.trust.update(self.now, obs)
        self.qm.evaluate(self.now, recs)
        self.trust_ms.append((time.perf_counter() - t0) * 1000)
        for d in self.qm.held - prev_held:
            self.quarantined_ever.add(d); self.first_held.setdefault(d, self.now)
        released = prev_held - self.qm.held
        if self.f["trust"] and released and self.routing and self.worker.state is not None and not self.in_recovery:
            for ev in self.log.read_after(self.worker.state.offsets, 0):
                if ev.device_id in released: self.worker.state.apply(ev)
        for d in self.wl.devices:                                         # confusion over device-time windows (unit = device x 5 s window)
            lab = self.wl.gt.label_in(d, self.now - self.cfg.trust.window_s, self.now)
            if lab == RECOMMENDER: self.conf["excluded_recommender_only"] += 1; continue
            pos, pred = lab in (COMPROMISED, REPLAYER), self.qm.is_held(d)
            self.conf[("TP" if pred else "FN") if pos else ("FP" if pred else "TN")] += 1
        if self.keep_trace:
            self.trace.append({"trust": {d: round(r.decision_score, 3) for d, r in recs.items()}, "t": self.now, "held": sorted(self.qm.held)})

    def _checkpoint(self, urgent=False):
        st = self.worker.state
        meta = {"urgent": urgent, "trust": {d: round(self.trust.score(d), 3) for d in self.wl.devices}, "held": sorted(self.qm.held), "schema": 1}
        m = self.ckpt.capture(st.snapshot(), self.now, meta)
        self.lin_snap[m.version] = set(st.applied_ids or ())
        if self.cfg.sim.corrupt_latest_checkpoint and m.version % 2 == 0: pass
        if urgent: self.urgent_ckpts += 1

    # ---- fault handling ----------------------------------------------------------------------
    def _probe_detect(self, t_down):
        cc = self.cfg.cost
        P, k = (cc.health_period_s, cc.health_threshold) if self.f["micro"] else (cc.liveness_period_s, cc.liveness_threshold)
        first = (math.floor(t_down / P) + 1) * P
        return first + (k - 1) * P

    def _crash(self, t_inject, kind, restart_failures=0, outage_s=0.0):
        t_down = self.now
        self.worker.kill(); self.routing = False; self.in_recovery = True
        t_det = self._probe_detect(t_down)
        self.advance(max(0.0, t_det - self.now))
        out = self.orch.recover(kind, t_inject, t_down, t_det, restart_failures, (t_down + outage_s) if outage_s else None)
        self.in_recovery = False
        if out.outcome == "FAILED":
            self.downtimes.append((t_down, self.cfg.sim.duration_s)); self.worker.alive = False
        else: self.downtimes.append((t_down, out.t_recovered))
        self.next_chk = self.now + self.cfg.sim.tau_chk_s
        return out

    def _pressure(self, f):
        sc, cc = self.cfg.sim, self.cfg.cost
        onset, ramp, peak = self.now, 20.0, 0.62
        self.pressure_active = True; self.det.run = 0
        det_t = None; level = 0; crashed = False
        for k in range(int(f.dur) + 1):
            frac = min(1.0, k / ramp)
            base = self.wl.telemetry[min(len(self.wl.telemetry) - 1, int(onset) + k)]
            cpu, mem, err, net = float(base[0]), float(base[1]), float(base[2]), float(base[3])
            if f.resource == "cpu": cpu += peak * frac
            else: mem += 0.55 * frac
            err += 0.15 * frac; net -= 0.20 * frac
            u_raw = cpu if f.resource == "cpu" else mem
            if self.f["degrade"] and det_t is not None:
                level = int(max(0, min(3, math.floor((u_raw - sc.util_threshold) / sc.delta_u))))
                if level > 0 and self.orch.state != RState.DEGRADED and self.orch.state in (RState.NORMAL, RState.RECOVERED):
                    self.orch.to(RState.DEGRADED, "anomaly_pressure", f"degradation level {level}: shed non-critical analytics; safety-critical loops untouched")
                self.degrade_level_max = max(self.degrade_level_max, level)
            eff = min(1.0, (cpu if f.resource == "cpu" else mem) - 0.25 * level)
            fired, h = self.det.step(min(1, cpu - (0.25 * level if f.resource == "cpu" else 0)), min(1, mem - (0.25 * level if f.resource == "mem" else 0)), min(1, err), max(0, net))
            if fired and det_t is None:
                det_t = self.now; self.det_alarms.append(self.now - onset)
                if self.f["detect"] and self.worker.alive and self.routing:
                    if self.orch.state in (RState.NORMAL, RState.RECOVERED):
                        pass
                    self._checkpoint(urgent=True)                 # predictor-triggered urgent checkpoint
            if eff >= 0.97 and not crashed:
                crashed = True
                self.pressure_active = False
                if self.orch.state == RState.DEGRADED: self.orch.to(RState.SUSPECTED, "resource_exhaustion", "pressure not mitigated; worker lost")
                self.orch.state = RState.NORMAL if self.orch.state == RState.SUSPECTED else self.orch.state
                return self._crash(onset, "pressure")
            if k < int(f.dur): self.advance(1.0)
        self.pressure_active = False
        if self.orch.state == RState.DEGRADED: self.orch.to(RState.NORMAL, "pressure_cleared", "restore full analytics fidelity")
        return None

    def run(self) -> "World":
        sc = self.cfg.sim; D = sc.duration_s
        faults = list(self.wl.faults); i = 0
        while self.now < D - 1e-9 and i <= len(faults):
            if i < len(faults) and faults[i].t < D:
                f = faults[i]; i += 1
                if self.orch.state == RState.FAILED: continue    # needs manual review; further faults are not auto-handled
                self.advance(max(0.0, f.t - self.now))
                if self.now >= D: break
                if f.kind == "crash": self._crash(self.now, "crash", f.restart_failures, f.outage_s)
                elif f.kind == "partition": self.partitions.append((self.now, self.now + f.dur))
                elif f.kind == "pressure": self._pressure(f)
            else:
                self.advance(D - self.now); break
        return self

    # ---- metrics -----------------------------------------------------------------------------
    def metrics(self, meter: dict | None = None) -> dict:
        sc, gt = self.cfg.sim, self.wl.gt; D = sc.duration_s
        outs = [o for o in self.orch.outcomes if o.outcome != "FAILED" or True]
        down = sum(min(b, D) - a for a, b in self.downtimes)
        n_out = len(self.downtimes)
        mttr_inj = [o.t_recovered - o.t_inject for o in outs if o.outcome == "RECOVERED"]
        mttr_down = [o.t_recovered - o.t_down for o in outs if o.outcome == "RECOVERED"]
        mttd = [o.t_detect - o.t_inject for o in outs]
        avail = 1.0 - down / D
        uptime = D - down
        mtbf = uptime / n_out if n_out else float("nan")
        mttr_p = float(np.mean(mttr_inj)) if mttr_inj else float("nan")
        formula = mtbf / (mtbf + mttr_p) if n_out and mttr_inj else float("nan")
        st = self.worker.state
        ok_ids = {e.event_id for e in self.log.all_ok()}
        B, P = gt.benign_ids & self.arrived, gt.poison_ids & self.arrived     # exclude events scheduled after the run ended
        applied = st.applied_ids if st is not None and st.applied_ids is not None else set()
        applied_B = applied & B; applied_P = applied & P
        not_persisted = len(B - ok_ids)
        held_dev = self.qm.held if self.f["trust"] else set()
        lost_total = len(B) - len(applied_B)
        held_benign = sum(1 for e in self.log.all_ok() if e.event_id in B and e.device_id in held_dev and e.event_id not in applied)
        lost_after = max(0, lost_total - not_persisted - held_benign)
        # fidelity vs oracle zone means
        zs, zc = defaultdict(float), defaultdict(int)
        for e in self.wl.events_by_sec:
            for ev in e:
                if ev.event_id in B and ev.event_id not in getattr(self, "_seen_o", set()): pass
        seen = set()
        for lst in self.wl.events_by_sec:
            for ev in lst:
                if ev.event_id in B and ev.event_id not in seen:
                    seen.add(ev.event_id); z = self.wl.zones[ev.device_id]; zs[z] += ev.payload["v"]; zc[z] += 1
        zm = st.zone_means() if st is not None else {}
        mae = float(np.mean([abs(zm[z] - zs[z] / zc[z]) for z in zs if z in zm])) if zm else float("nan")
        rep = [o.replay for o in outs if o.replay is not None]
        elig = sum(r.eligible for r in rep); app = sum(r.applied for r in rep)
        eids = set().union(*[r.eligible_ids for r in rep]) if rep else set()
        settled = len(eids & applied) / len(eids) if eids else float("nan")
        c = self.conf
        p, r, f1 = prf(c["TP"], c["FP"], c["FN"])
        benign_devs = [d for d in self.wl.devices if gt.label_in(d, 0, D) == BENIGN]
        fq = len([d for d in benign_devs if d in self.quarantined_ever]) / len(benign_devs) if benign_devs else float("nan")
        attackers = [d for d in self.wl.devices if gt.label_in(d, 0, D) in (COMPROMISED, REPLAYER)]
        delays = [self.first_held[d] - min(a for a, b, l in gt.intervals[d]) for d in attackers if d in self.first_held]
        sizes = [m.size for m in self.ckpt.items]
        cm = self.ckpt.stats["capture_ms"]
        tau = sc.tau_chk_s
        res = {
            "config": self.name, "seed": self.wl.seed, "n_outages": n_out, "n_failed_recoveries": sum(1 for o in outs if o.outcome == "FAILED"),
            "mttd_s": float(np.mean(mttd)) if mttd else float("nan"),
            "mttr_s": mttr_p, "mttr_from_down_s": float(np.mean(mttr_down)) if mttr_down else float("nan"),
            "downtime_s": down, "availability": avail, "mtbf_s": mtbf, "availability_formula": formula,
            "availability_crosscheck_warning": bool(formula == formula and abs(formula - avail) > 1e-4),
            "generated_events": len(B) + len(P), "generated_benign": len(B), "generated_poison": len(P),
            "persisted_events": len(ok_ids), "never_persisted_benign": not_persisted, "partition_overflow_lost": self.lost_partition,
            "duplicate_suppressed_ingress": self.ingress.counters["duplicates"], "corrupted_events": self.ingress.counters["corrupted"],
            "stale_replay_detected": self.ingress.counters["stale_replay"], "id_conflicts": self.ingress.counters["id_conflict"],
            "benign_applied": len(applied_B), "benign_lost_total": lost_total, "benign_lost_after_persist": lost_after,
            "benign_held_quarantine": held_benign, "benign_loss_rate": lost_total / len(B) if B else float("nan"),
            "poison_applied": len(applied_P), "contamination_rate": len(applied_P) / len(P) if P else float("nan"),
            "zone_mean_mae": mae,
            "replay_eligible": elig, "replay_applied": app, "replay_success_rate": settled, "replay_success_at_handoff": app / elig if elig else float("nan"), "replay_handed_over": sum(r.handed_over for r in rep), "dep_skipped": (st.dep_skipped if st else 0),
            "replay_expired_deadline": sum(r.expired_deadline for r in rep), "replay_expired_retention": sum(r.expired_retention for r in rep),
            "replay_unrecoverable_gaps": sum(r.unrecoverable_gaps for r in rep), "replay_held_quarantine": sum(r.held_quarantine for r in rep),
            "replay_duplicate_suppressed": sum(r.duplicate_suppressed for r in rep), "replay_blocked_dependency": sum(r.blocked_dependency for r in rep),
            "trust_TP": c["TP"], "trust_FP": c["FP"], "trust_TN": c["TN"], "trust_FN": c["FN"],
            "trust_precision": p, "trust_recall": r, "trust_f1": f1, "false_quarantine_rate": fq,
            "trust_detection_delay_s": float(np.mean(delays)) if delays else float("nan"), "attackers": len(attackers),
            "detector_alarm_delay_s": float(np.mean(self.det_alarms)) if self.det_alarms else float("nan"),
            "detector_false_alarms": self.false_alarms, "pressure_faults": sum(1 for f in self.wl.faults if f.kind == "pressure"),
            "pressure_detected": len(self.det_alarms), "degrade_level_max": self.degrade_level_max, "urgent_checkpoints": self.urgent_ckpts,
            "ckpt_count": self.ckpt.stats["captures"], "ckpt_size_mean_B": float(np.mean(sizes)) if sizes else float("nan"),
            "ckpt_capture_ms_mean": float(np.mean(cm)) if cm else float("nan"), "ckpt_capture_ms_p95": float(np.percentile(cm, 95)) if cm else float("nan"),
            "ckpt_overhead_ratio": (float(np.mean(cm)) / 1000.0 / tau) if cm else float("nan"),
            "ckpt_storage_MB_per_hr": (float(np.mean(sizes)) * 3600 / tau / 1e6) if sizes else float("nan"),
            "ckpt_retention_MB": sum(sizes) / 1e6, "restore_ms_mean": float(np.mean([o.restore_ms for o in outs if o.restore_ms])) if any(o.restore_ms for o in outs) else float("nan"),
            "ckpt_age_at_failure_s": float(np.nanmean([o.ckpt_age_s for o in outs])) if outs and any(o.ckpt_age_s == o.ckpt_age_s for o in outs) else float("nan"),
            "trust_update_ms_mean": float(np.mean(self.trust_ms)) if self.trust_ms else float("nan"),
            "events_held_quarantine_live": self.held_count, "state_hash": st.state_hash() if st else "",
            "final_state": self.orch.state.value,
        }
        if meter: res.update({"energy_J": meter["joules"], "energy_method": meter["method"], "cpu_s": meter["cpu_s"]})
        return res


_WL_CACHE: dict = {}


def run_one(cfg: Config, seed: int, name: str, workdir: str | None = None, keep_trace=False, world_hook=None) -> dict:
    key = (seed, cfg.sim.n_devices, cfg.sim.zone_size, cfg.sim.rate_hz, cfg.sim.duration_s, cfg.sim.scenario, cfg.sim.attack, cfg.sim.attack_frac,
           cfg.sim.attack_intensity, cfg.sim.attack_start_s, cfg.sim.retention_s)
    wl = _WL_CACHE.get(key)
    if wl is None:
        if len(_WL_CACHE) > 4: _WL_CACHE.clear()
        wl = _WL_CACHE[key] = generate(seed, cfg)
    own = workdir is None
    wd = tempfile.mkdtemp(prefix=f"tsd_{name}_{seed}_") if own else workdir
    meter = EnergyMeter()
    try:
        w = World(cfg, wl, name, wd); w.keep_trace = keep_trace
        if world_hook: world_hook(w)
        w.run()
        res = w.metrics(meter.stop())
        if keep_trace: res["_world"] = w
        return res
    finally:
        if own and not keep_trace: shutil.rmtree(wd, ignore_errors=True)
