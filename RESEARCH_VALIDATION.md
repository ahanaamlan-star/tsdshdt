# RESEARCH_VALIDATION.md — reviewer concern → implementation → evidence → remaining limitation
Evidence values live in `PAPER_TABLES.md` (generated from `RESULTS/`).

| Reviewer concern | Implementation | Test / experiment | Remaining limitation |
|---|---|---|---|
| R1/R3 Ablation of components | Config ladder A0–A5 (`config.py`) | `experiments.run --suite ablation`, `ablation_equal_detection` (Tables P1,P2); paired tests + Holm | MTTR gap A3→A4 is partly probe cadence by construction; P2 isolates it |
| R1/R3 Prototype with real containers/brokers/failure injection | MQTT ingress, worker as separate process/container, Docker healer, fault injection API | `test_api_live.py`, `test_integration_mqtt.py`, `live_run` (Table P16) | Docker Compose NOT executed in build env; no physical IoT |
| R1 Broader baselines | Restart-only (A0), IsolationForest detector | Table P14 | No SF-DTM, CRIU or other recovery approach reimplemented; LSTM NOT RUN |
| R1/R3 Adversarial security evaluation | Attacks: single, collusion, bad-mouthing, on-off, replay, poisoning, compromised high-trust | `--suite attacks` (P4), tests in `test_trust.py` | On-off, replay and subtle poisoning show low recall — reported honestly |
| R1 Overhead / scalability / density | Measured checkpoint size/time, trust-update time | `scaling`, `devices`, `density`, `event_rate` (P9–P11, P15) | End-to-end only up to few hundred devices; 1k–10k are micro-benchmarks only |
| R3 Availability vs MTBF/MTTR (Eq. 13) | Availability measured as 1−downtime/obs; MTBF/MTTR derived from same runs | `test_metrics.py`; independently recomputed from `ablation/runs.csv` (all 180 runs): MTBF/(MTBF+MTTR) equals measured availability to <1e-4 **when MTTR is measured from outage onset** (`mttr_from_down_s`). Using MTTR from fault injection (`mttr_s`, includes detection time before the service is down) does NOT satisfy Eq. 13 — this is the likely source of the paper's Table 3 inconsistency; the harness flag `availability_crosscheck_warning` uses the injection-based MTTR and therefore fires in most runs by design | Paper must state which MTTR Eq. 13 uses; old Table 3 numbers not reproduced |
| R3 Baseline fairness / trace mapping | Fixed configs, same seeded workload and faults across configs (paired) | `suite_definition.json`, `config_snapshot.json` | Google-trace mapping NOT implemented (synthetic workload) |
| R3 Replay ordering/consistency | Per-device FIFO + cross-device deps hard constraints; trust only reorders causally-ready heads | `test_replay.py`, `invariants`, verifier | Gap-timeout skipping loses events by design (counted) |
| R3 Power measurement | `energy.py` (RAPL or labelled CPU-time estimate) | Table P14 | Estimate, not wattmeter |
| R3 RPO vs checkpoint interval/replay window | Checkpoint interval sweep; retention sweep | `ckpt_interval`, `retention` (P5,P6) | — |
| R2 Anomaly detection details, TRM, M2M, LTS | `anomaly.py`, `trust.py` | Manuscript edits (separate file) | LSTM/LTS naming to be clarified by authors |
