# Experiment protocol

Run everything: `./scripts/run_all_experiments.sh` (≈ 25 min on 2 cores). One suite: `python -m experiments.run --suite <name> --seeds 30` (from the repo root with `PYTHONPATH=backend:.`).

| Suite | Purpose | Seeds used for the shipped results |
|---|---|---|
| ablation / ablation_equal_detection / ablation_noattack | A0–A5; same probes for all; no attack | 30 |
| attacks | single, collusion, bad-mouthing, on-off, replay, poisoning, compromised high-trust | 30 |
| ckpt_interval, retention, partition | RPO, expired retention, publisher buffer | 30 |
| event_rate, density, replay_constrained, trust_weights | sensitivity | 30 |
| devices | 100 / 500 devices end-to-end | 5 |
| calibrate | θ_low chosen on calibration seeds, scored on held-out seeds | see `RESULTS/calibration` |
| detector, scaling | detector comparison; component micro-benchmarks | see `RESULTS/` |
| live_run | real worker process, SIGKILL, wall clock | 3 |

Seeds are paired across configurations. Statistics: mean with t-interval; paired t-test (n ≥ 8 and Shapiro-Wilk on differences p > 0.05) else Wilcoxon signed-rank; Cohen's dz; Holm correction within a suite. Each `RESULTS/<suite>/` holds `runs.csv`, `aggregate.csv`, `paired_tests.csv`, `config_snapshot.json`, `versions.json`, `summary.json`. Then `python -m experiments.paper_tables` writes `PAPER_TABLES.md`.

Availability / Eq. 13: use `mttr_from_down_s` (from outage onset) with `mtbf_s`. `mttr_s` runs from fault injection and includes detection time.
