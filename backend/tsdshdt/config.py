"""Configuration. Every number here is a documented demonstrator default, not a calibrated result."""
from __future__ import annotations
import dataclasses, yaml
from dataclasses import dataclass, field


@dataclass
class TrustCfg:
    alpha: float = 0.6            # Eq. direct-trust blend with prior
    lam: float = 0.02             # time-decay rate per second
    history_n: int = 20           # bounded history window (interaction windows)
    window_s: float = 5.0         # trust update window
    omega: tuple = (0.5, 0.25, 0.25)   # weights for (direct, indirect, contextual); sum to 1
    beta: tuple = (0.4, 0.3, 0.3)      # contextual feature weights; sum to 1
    gamma: float = 6.0
    theta_ctx: float = 0.5
    prior: float = 0.5            # cold-start neutral prior
    min_obs_conf: int = 3         # windows of history for full confidence
    recommender_cap: float = 0.35 # max normalised share of one recommender
    aggregation: str = "trimmed"  # weighted | trimmed | median
    trim_frac: float = 0.2
    theta_high: float = 0.7       # demonstrator default, NOT calibrated
    theta_low: float = 0.4        # demonstrator default, NOT calibrated
    release_margin: float = 0.1   # hysteresis for auto-release
    rt_ref_ms: float = 40.0
    z_soft: float = 2.0           # plausibility z below which an event is fully good
    z_hard: float = 5.0           # z at/after which an event counts as bad


@dataclass
class CostCfg:
    """Modelled time costs used only in the virtual-clock simulator. Live mode measures real time."""
    liveness_period_s: float = 10.0     # Kubernetes default periodSeconds
    liveness_threshold: int = 3         # Kubernetes default failureThreshold
    health_period_s: float = 2.0        # TSD-SHDT health manager probe period
    health_threshold: int = 2
    restart_s: float = 2.0              # container restart + process start
    ready_s: float = 1.0                # readiness-probe pass
    backoff_baseline: tuple = (10.0, 20.0, 40.0)   # CrashLoopBackOff-like
    backoff_micro: tuple = (1.0, 2.0)
    max_retries_before_escalation: int = 2
    escalation_s: float = 8.0           # replacement instance on a fresh node
    restore_fixed_s: float = 0.2
    restore_Bps: float = 200e6
    replay_eps: float = 1500.0          # replay throughput, events/s
    verify_s: float = 0.3


@dataclass
class SimCfg:
    n_devices: int = 40
    zone_size: int = 8
    rate_hz: float = 1.0
    duration_s: float = 300.0
    tau_chk_s: float = 30.0
    retention_s: float = 600.0          # durable log retention
    event_ttl_s: float = 600.0          # event useful-life at apply time (replay deadline)
    deadline_s: float = 60.0            # soft deadline used for scheduling urgency
    gap_timeout_s: float = 10.0
    publisher_buffer_events: int = 100  # MQTT QoS1 persistent-session redelivery depth per device
    scenario: str = "mixed"
    attack: str = "none"                # none|single|collusion|badmouth|onoff|highcompromised|replay|poison
    attack_frac: float = 0.2
    attack_intensity: float = 6.0       # sigma multiples of bias
    attack_start_s: float = 60.0
    checkpoint_task_records: int = 200  # |T|: DT task records per snapshot
    checkpoint_task_dims: int = 16
    theta_health: float = 0.7
    theta_low_health: float = 0.4
    util_threshold: float = 0.6
    delta_u: float = 0.12
    retain_checkpoints: int = 3
    corrupt_latest_checkpoint: bool = False
    dup_rate: float = 0.01              # network duplicate deliveries
    delay_rate: float = 0.01            # delayed (out-of-order) deliveries, 1-5 s


@dataclass
class Config:
    trust: TrustCfg = field(default_factory=TrustCfg)
    cost: CostCfg = field(default_factory=CostCfg)
    sim: SimCfg = field(default_factory=SimCfg)
    seeds: int = 30
    configs: tuple = ("A0", "A1", "A2", "A3", "A4", "A5")


FEATURES = {  # ablation ladder
    "A0": dict(ckpt=False, replay=False, trust=False, micro=False, degrade=False, detect=False),
    "A1": dict(ckpt=True,  replay=False, trust=False, micro=False, degrade=False, detect=False),
    "A2": dict(ckpt=True,  replay=True,  trust=False, micro=False, degrade=False, detect=False),
    "A3": dict(ckpt=True,  replay=True,  trust=True,  micro=False, degrade=False, detect=False),
    "A4": dict(ckpt=True,  replay=True,  trust=True,  micro=True,  degrade=False, detect=False),
    "A5": dict(ckpt=True,  replay=True,  trust=True,  micro=True,  degrade=True,  detect=True),
}
DESCRIPTIONS = {
    "A0": "Restart-only (Kubernetes-liveness-like): probe, restart container, fresh empty DT state, no checkpoint, no durable replay.",
    "A1": "Checkpoint + restore only: restore latest valid checkpoint; events after it are not replayed.",
    "A2": "Checkpoint + durable replay: restore then replay durable log after offsets, per-device FIFO, no trust.",
    "A3": "A2 + trust-aware admission (quarantine) and trust/deadline/age scheduling among causally-ready streams.",
    "A4": "A3 + container micro-healing: fast health probes, bounded quick retries, escalation to replacement.",
    "A5": "Full TSD-SHDT: A4 + threshold anomaly detection (urgent checkpoint) + graceful degradation.",
}


def _merge(dc, d: dict):
    for k, v in (d or {}).items():
        cur = getattr(dc, k)
        if dataclasses.is_dataclass(cur): _merge(cur, v)
        else: setattr(dc, k, tuple(v) if isinstance(cur, tuple) else v)
    return dc


def load_config(path: str | None = None, overrides: dict | None = None) -> Config:
    cfg = Config()
    if path:
        with open(path) as f: _merge(cfg, yaml.safe_load(f) or {})
    if overrides: _merge(cfg, overrides)
    return cfg


def to_dict(cfg: Config) -> dict:
    return dataclasses.asdict(cfg)
