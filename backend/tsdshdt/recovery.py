"""Recovery orchestrator: explicit state machine + recovery procedure shared by the virtual-clock simulator
and the live (real-process / container) service. `env` supplies time, worker, log, checkpoints, trust."""
from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
from .replay import ReplayEngine, ReplayStats
from .twin import DTState


class RState(str, Enum):
    NORMAL = "NORMAL"; SUSPECTED = "SUSPECTED"; ISOLATING = "ISOLATING"; CHECKPOINT_SELECT = "CHECKPOINT_SELECT"
    RESTORING = "RESTORING"; REPLAYING = "REPLAYING"; VERIFYING = "VERIFYING"; DEGRADED = "DEGRADED"
    RECOVERED = "RECOVERED"; FAILED = "FAILED"


ALLOWED = {
    RState.NORMAL: {RState.SUSPECTED, RState.DEGRADED}, RState.RECOVERED: {RState.SUSPECTED, RState.DEGRADED, RState.NORMAL},
    RState.DEGRADED: {RState.NORMAL, RState.SUSPECTED, RState.RECOVERED},
    RState.SUSPECTED: {RState.ISOLATING, RState.NORMAL, RState.DEGRADED},
    RState.ISOLATING: {RState.CHECKPOINT_SELECT, RState.RECOVERED, RState.FAILED},
    RState.CHECKPOINT_SELECT: {RState.RESTORING, RState.REPLAYING, RState.VERIFYING, RState.RECOVERED, RState.FAILED},
    RState.RESTORING: {RState.REPLAYING, RState.VERIFYING, RState.FAILED},
    RState.REPLAYING: {RState.VERIFYING, RState.FAILED},
    RState.VERIFYING: {RState.RECOVERED, RState.FAILED}, RState.FAILED: {RState.SUSPECTED, RState.NORMAL},
}


@dataclass
class Transition:
    t: float; frm: str; to: str; trigger: str; decision: str


@dataclass
class RecoveryOutcome:
    fault: str
    t_inject: float
    t_down: float
    t_detect: float
    t_recovered: float = float("nan")
    outcome: str = "RECOVERED"
    ckpt_version: int = 0
    ckpt_age_s: float = float("nan")
    fallbacks: list = field(default_factory=list)
    replay: ReplayStats | None = None
    restore_ms: float = 0.0
    verify_issues: list = field(default_factory=list)
    transitions: list = field(default_factory=list)
    mechanism: str = ""

    @property
    def mttr(self): return self.t_recovered - self.t_inject
    @property
    def downtime(self): return self.t_recovered - self.t_down


class Orchestrator:
    def __init__(self, features: dict, cfg, env):
        self.f, self.cfg, self.env = features, cfg, env
        self.state = RState.NORMAL
        self.transitions: list[Transition] = []
        self.outcomes: list[RecoveryOutcome] = []

    def to(self, new: RState, trigger: str, decision: str = ""):
        if new not in ALLOWED.get(self.state, set()) and new != self.state:
            raise RuntimeError(f"illegal transition {self.state} -> {new}")
        tr = Transition(self.env.now, self.state.value, new.value, trigger, decision)
        self.transitions.append(tr); self.state = new
        if hasattr(self.env, "on_transition"): self.env.on_transition(tr)
        return tr

    # -- container restart with bounded retry / escalation -------------------------------------
    def _restart(self, fault_restart_failures: int, outage_until: float | None):
        cc, env, micro = self.cfg.cost, self.env, self.f["micro"]
        if outage_until is not None and env.now < outage_until:
            env.advance(outage_until - env.now)                        # no capacity anywhere until then
        backoffs = cc.backoff_micro if micro else cc.backoff_baseline
        for k in range(fault_restart_failures):
            env.pay(cc.restart_s)                                      # attempt that fails to become ready
            if micro and k + 1 > cc.max_retries_before_escalation: break
            env.pay(backoffs[min(k, len(backoffs) - 1)])
        if micro and fault_restart_failures > cc.max_retries_before_escalation:
            env.pay(cc.escalation_s); return "escalated_to_replacement"
        env.pay(cc.restart_s)
        env.worker_restart()
        env.pay(cc.ready_s)
        return "restarted"

    def recover(self, fault: str, t_inject: float, t_down: float, t_detect: float, restart_failures=0, outage_until=None) -> RecoveryOutcome:
        env, f, cc = self.env, self.f, self.cfg.cost
        out = RecoveryOutcome(fault, t_inject, t_down, t_detect)
        n0 = len(self.transitions)
        self.to(RState.SUSPECTED, "health_probe_failed", f"worker unhealthy; detected after {t_detect - t_down:.1f}s")
        env.set_routing(False)
        self.to(RState.ISOLATING, "mark_unready", "stop routing to worker; ingress keeps persisting events")
        how = self._restart(restart_failures, outage_until)
        out.mechanism = how
        # ---- checkpoint selection
        if not f["ckpt"]:
            self.to(RState.RECOVERED, "restart_only", "no checkpoint; fresh empty DT state; no verifier"); env.set_routing(True)
            out.t_recovered = env.now; out.outcome = "RECOVERED"; out.transitions = self.transitions[n0:]; self.outcomes.append(out); return out
        self.to(RState.CHECKPOINT_SELECT, "restart_ok", "select newest checksum-valid checkpoint")
        fb: list = []
        m, snap, ms = env.ckpt.latest_valid(fb)
        out.fallbacks = fb; out.restore_ms = ms
        if m is None:
            out.ckpt_version = 0
            self.transitions.append(Transition(env.now, "CHECKPOINT_SELECT", "CHECKPOINT_SELECT", "no_valid_checkpoint", "starting from empty state; replay from log origin if enabled"))
        else:
            out.ckpt_version = m.version; out.ckpt_age_s = t_down - m.created
            self.to(RState.RESTORING, "checkpoint_selected", f"v{m.version} age {t_down - m.created:.1f}s, skipped {len(fb)} invalid")
            env.pay(cc.restore_fixed_s + m.size / cc.restore_Bps)
            env.worker_restore(snap, m)
        # ---- replay
        eng_state = env.worker_state()
        if f["replay"]:
            self.to(RState.REPLAYING, "state_restored", "replay durable log after checkpoint offsets (per-device FIFO + causal deps)")
            policy = "trust" if f["trust"] else "fifo"
            eng = ReplayEngine(self.cfg.sim, cc, policy)
            lo = (m.low_pos if m is not None else 0)
            if hasattr(env, 'begin_replay'): env.begin_replay()
            evs = env.log.read_after(eng_state.offsets, lo)
            held = env.is_held if f["trust"] else (lambda d: False)
            ts = env.trust_score if f["trust"] else (lambda d: 0.5)
            out.replay = eng.run(eng_state, evs, env.now, ts, held, env.advance_replay, env.fetch_new, record_order=env.record_order, on_apply=env.on_apply)
            sc = self.cfg.sim
            out.replay.unrecoverable_gaps += eng_state.skip_gaps(now=env.now, timeout=sc.gap_timeout_s)
        # ---- verify
        self.to(RState.VERIFYING, "replay_done" if f["replay"] else "restore_done", "invariants, offsets monotone, checksum, trust state")
        env.pay(cc.verify_s)
        issues = list(eng_state.invariants())
        if m is not None:
            for d, s in m.offsets.items():
                if eng_state.offsets.get(d, 0) < s: issues.append("OFFSET_REGRESSION")
        if env.force_verify_fail: issues.append("INJECTED_VERIFICATION_FAILURE")
        out.verify_issues = issues
        if issues:
            self.to(RState.FAILED, "verification_failed", ",".join(issues)); out.outcome = "FAILED"
            out.t_recovered = float("nan"); out.transitions = self.transitions[n0:]; self.outcomes.append(out); return out
        self.to(RState.RECOVERED, "verified", "service promoted: ready, routing resumed")
        env.set_routing(True)
        out.t_recovered = env.now; out.transitions = self.transitions[n0:]; self.outcomes.append(out)
        return out
