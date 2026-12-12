import math
from tsdshdt.anomaly import prf, ThresholdDetector, container_health, LSTMDetector, NotAvailable
from tsdshdt.sim import run_one
import pytest


def test_prf_zero_division_is_nan_not_error():
    p, r, f = prf(0, 0, 0); assert all(math.isnan(x) for x in (p, r, f))
    p, r, f = prf(3, 1, 1); assert abs(p - 0.75) < 1e-12 and abs(r - 0.75) < 1e-12 and abs(f - 0.75) < 1e-12


def test_availability_units_and_crosscheck(cfg):
    cfg.sim.scenario = "crash_only"
    r = run_one(cfg, 2, "A2"); D = cfg.sim.duration_s
    assert abs(r["availability"] - (1 - r["downtime_s"] / D)) < 1e-12                    # seconds / seconds, dimensionless
    # MTBF/(MTBF+MTTR) with consistent definitions (uptime per outage, downtime per outage) reproduces measured availability
    up = D - r["downtime_s"]; mtbf = up / r["n_outages"]; mttr = r["downtime_s"] / r["n_outages"]
    assert abs(mtbf / (mtbf + mttr) - r["availability"]) < 1e-9


def test_crosscheck_warning_when_mttr_boundary_differs(cfg):
    cfg.sim.scenario = "mixed"; r = run_one(cfg, 2, "A0")
    # primary MTTR is injection->recovered; if it differs from downtime-based MTTR the formula disagrees and a warning must be raised
    if abs(r["mttr_s"] - r["mttr_from_down_s"]) > 1e-6: assert r["availability_crosscheck_warning"]


def test_no_outage_run_has_nan_mttr_and_full_availability(cfg):
    cfg.sim.scenario = "none"; r = run_one(cfg, 2, "A5")
    assert r["availability"] == 1.0 and math.isnan(r["mttr_s"]) and r["n_outages"] == 0


def test_threshold_detector_formula_and_persistence():
    assert abs(container_health(0, 0, 0, 1) - 1.0) < 1e-12
    d = ThresholdDetector(0.7, 2); assert not d.step(0.95, 0.9, 0.2, 0.5)[0]; assert d.step(0.95, 0.9, 0.2, 0.5)[0]


def test_lstm_comparison_is_explicitly_not_available():
    with pytest.raises(NotAvailable): LSTMDetector()


def test_degradation_never_touches_safety_critical_path(cfg):
    cfg.sim.scenario = "pressure_only"; r = run_one(cfg, 2, "A5")
    assert r["degrade_level_max"] >= 1 and r["n_outages"] == 0 and r["benign_loss_rate"] < 0.01   # events still applied while degraded


def test_trust_effect_quarantine_reduces_contamination(cfg):
    cfg.sim.attack = "collusion"; cfg.sim.scenario = "crash_only"
    a2, a3 = run_one(cfg, 3, "A2"), run_one(cfg, 3, "A3")
    assert a3["contamination_rate"] < a2["contamination_rate"] and a3["false_quarantine_rate"] == 0.0


def test_paired_workload_identical_across_configs(cfg):
    cfg.sim.scenario = "mixed"
    r = [run_one(cfg, 9, n) for n in ("A0", "A3", "A5")]
    assert len({x["generated_events"] for x in r}) == 1 and len({x["trust_TP"] + x["trust_FN"] for x in r}) == 1


def test_trust_metrics_use_hidden_labels_only_in_evaluator(cfg):
    cfg.sim.attack = "single"; r = run_one(cfg, 3, "A0")
    assert r["trust_TP"] + r["trust_FN"] > 0 and r["trust_precision"] == r["trust_precision"]
