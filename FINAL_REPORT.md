# FINAL_REPORT
Built: simulator/library (`backend/tsdshdt`), live services (`backend/app`), dashboard (`frontend`), experiments, Compose files, docs.
Executed: pytest 59 passed (+1 integration, real amqtt broker + processes); frontend typecheck/vitest/build; simulation suites (ablation ×3 at 30 seeds; attacks, ckpt_interval, retention, partition at 30 seeds; event_rate, density, replay_constrained, trust_weights at 30 seeds; devices at 5 seeds); calibration; live-process run (3 seeds).
NOT executed: Docker Compose, Mosquitto, LSTM, SF-DTM, CRIU, physical IoT, >500-device end-to-end.
Caveats: see README "Limitations". Paired-test dz for near-constant differences (e.g. A1−A0 MTTR) is degenerate and should not be quoted.

Update: `docker compose config` valid; DockerRuntime tested against a real daemon with a stand-in container (restart-timeout bug fixed). Compose up / image builds / Mosquitto NOT executed (Docker Hub blocked in sandbox).

Independent recomputation (Claude Science plugin) of ablation means/95% CIs from `ablation/runs.csv`: all 24 metric×config rows match the harness. Eq. 13 holds exactly when MTTR is measured from outage onset (see RESEARCH_VALIDATION.md).
