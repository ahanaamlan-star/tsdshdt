from tsdshdt.sim import run_one


def test_outage_longer_than_retention_expires_events_and_is_reported(cfg):
    cfg.sim.scenario = "long_outage"; cfg.sim.retention_s = 100.0; cfg.sim.duration_s = 420.0
    r = run_one(cfg, 2, "A2")
    assert r["replay_expired_retention"] > 0                      # events older than retention cannot be replayed
    assert r["benign_loss_rate"] > 0.05 and r["final_state"] == "RECOVERED"


def test_short_outage_within_retention_loses_nothing(cfg):
    cfg.sim.scenario = "crash_only"; cfg.sim.retention_s = 600.0
    assert run_one(cfg, 2, "A2")["replay_expired_retention"] == 0


def test_network_partition_within_publisher_buffer_is_fully_redelivered(cfg):
    cfg.sim.scenario = "partition"; cfg.sim.publisher_buffer_events = 100
    r = run_one(cfg, 3, "A2")
    assert r["partition_overflow_lost"] == 0 and r["never_persisted_benign"] == 0
    assert r["availability"] == 1.0                              # a partition is not a worker outage


def test_partition_beyond_buffer_reports_bounded_loss_separately(cfg):
    cfg.sim.scenario = "partition_crash"; cfg.sim.publisher_buffer_events = 20
    r = run_one(cfg, 3, "A2")
    assert r["partition_overflow_lost"] > 0 and r["never_persisted_benign"] > 0
    assert r["replay_success_rate"] > 0.95                       # replay denominator excludes never-persisted events
    assert r["benign_loss_rate"] > 0
