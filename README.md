# TSD-SHDT demonstrator

Software prototype of the *Trust-Aware Self-Dual Self-Healing Digital Twin* framework for Cloud-IoT: MQTT ingress with durable event log, trust engine, checkpoint manager, recovery-orchestrator state machine, trust-aware replay, worker "container" healing, and a dashboard — plus an experiment harness (ablation A0–A5, attacks, sensitivity, statistics).

**This is a software testbed, not physical IoT validation.** See "What was and was not executed".

## Quick start
**Docker (intended path):** `docker compose up --build` → dashboard http://localhost:8080, API http://localhost:8000/docs. Stop: `docker compose down`; reset all state: `docker compose down -v`.
**No Docker:** `./scripts/run_local.sh` → http://localhost:8000 (embedded amqtt broker, worker as a separate OS process). Prereqs: Python ≥3.11, Node ≥20 (only to build the UI), macOS / Linux / WSL2.

## Architecture
```
sensor-simulator ──MQTT QoS1──► broker ──► ingress (schema/hash/dup/gap/plausibility → SQLite WAL, commit before ack)
                                              │ trust engine (hidden ground truth NOT reachable) → admit / quarantine
                                              ▼
                           DT worker (separate container/process)  ◄── checkpoint manager (sha256, atomic, own volume)
                                              ▲                         recovery orchestrator: NORMAL→SUSPECTED→ISOLATING→CHECKPOINT_SELECT
                    health monitor / healer ──┘                          →RESTORING→REPLAYING→VERIFYING→RECOVERED | DEGRADED | FAILED
```
Ablation ladder: A0 restart-only · A1 +checkpoint/restore · A2 +durable replay · A3 +trust admission & scheduling · A4 +micro-healing · A5 +threshold detection & graceful degradation.
A0 is **not** SF-DTM (no SF-DTM reimplementation exists here).

## Demo walkthrough
1. Open the dashboard; *Overview* shows live ingest and the state machine. 2. *Experiments → live*: inject "kill worker" → watch SUSPECTED→…→RECOVERED, MTTD/MTTR, replay count. 3. Start an attack (collusion, on-off, replay, poisoning) → *Trust* tab shows device trust, quarantine, ground-truth evaluator. 4. Partition the network → ingress pauses, resumes. 5. *Results* tab renders `RESULTS/`.

## Tests and experiments
`cd backend && pytest` (unit + live API + simulation; `pytest -m integration` runs the broker+processes test). Frontend: `cd frontend && npm test`.
Experiments: `./scripts/run_all_experiments.sh` (or `python -m experiments.run --suite <name> --seeds 30`), then `python -m experiments.paper_tables` → `PAPER_TABLES.md`. Outputs, configs, seeds and versions are stored under `RESULTS/<suite>/`.

## Security notes
* `docker-compose.yml` mounts `/var/run/docker.sock` into the backend. **This grants root-equivalent host control to that container.** Use only on an isolated development machine. The healer accepts only the hard-coded container `tsd-dt-worker` and verbs restart/stop/start/inspect; the API/UI cannot name arbitrary containers or run commands.
* Mosquitto runs anonymous on the private compose network (dev only). No secrets are used or stored.
* Ground-truth labels live in `tsdshdt/evaluator` and the simulator; an AST test checks that control-plane modules never import them.

## Limitations (read before citing numbers)
* Simulator results use a virtual clock; probe/restart/restore/replay *durations are modelled* (`CostCfg`); checkpoint/trust times and the real library logic are measured. A0–A3 use 10 s×3 liveness probes, A4/A5 2 s×2, so MTTR gaps are largely probe-cadence-driven; `ablation_equal_detection` isolates that.
* Trust thresholds 0.7/0.4 are demonstrator defaults; `experiments.calibrate` evaluates alternatives on held-out seeds.
* Energy is a CPU-time×10 W estimate unless RAPL is readable. LSTM comparison NOT RUN (no torch).
* Amqtt (local fallback) does not queue offline QoS1 messages; Mosquitto does.
* Process-level, not container-level, live evidence; no physical IoT.

## What was and was not executed (build sandbox)
Executed: pytest suite, live API tests with a real worker process, MQTT integration test (amqtt), frontend typecheck/test/build, simulation suites in `RESULTS/`.
**NOT EXECUTED:** `docker compose up` (no Docker daemon in the sandbox), Mosquitto, LSTM, CRIU, SF-DTM, physical devices. Compose/Dockerfiles are untested.

## Troubleshooting
Port 8000/8080/1883 busy → stop the other process or edit ports. `docker.sock` permission denied → run Docker Desktop / add user to `docker` group. Blank dashboard locally → `cd frontend && npm run build`.

## Deploying the dashboard on Netlify
Netlify hosts static sites and short serverless functions; it **cannot run** the backend (long-lived MQTT client, worker process, SSE, SQLite, Docker control). So:
* **Option A (included, zero backend):** static results viewer. Connect the repo to Netlify (or `netlify deploy --build --prod`); `netlify.toml` runs `netlify/build_static.sh`, which builds the UI with `VITE_STATIC=1` and publishes the committed `RESULTS/` files. Tabs that need a live system show "no backend connected"; the Results tab and `PAPER_TABLES.md` work.
* **Option B (live):** run the backend yourself with `docker compose up` on a VPS/Render/Fly host, then replace `netlify/_redirects` with `/api/*  https://YOUR-BACKEND-HOST/api/:splat  200` plus `/*  /index.html  200`, and build without `VITE_STATIC`. Do not expose a backend with `docker.sock` mounted to the public internet; add authentication/HTTPS first.

## Going live: real backend on Render + dashboard on Netlify
The real system (MQTT broker + sensor simulator + DT worker process + API) runs as **one Docker web service** (`deploy/Dockerfile.allinone`, entry `scripts/serve_all.sh`). Netlify then serves only the dashboard, which calls that backend directly (no Netlify proxy, so the live SSE stream is not cut).
1. Push the project to GitHub. In Render: *New → Blueprint* → pick the repo (it reads `render.yaml`). Use at least the `starter` plan; free instances sleep and are too slow for meaningful recovery timings.
2. In Render set `TSD_CORS_ORIGINS` to your exact Netlify URL (e.g. `https://my-site.netlify.app`). Render generates `TSD_API_TOKEN`; copy it.
3. In Netlify → Site settings → Environment variables add `VITE_API_BASE` = your Render URL (e.g. `https://tsd-shdt-backend.onrender.com`, no trailing slash) and redeploy. With `VITE_API_BASE` set, `netlify/build.sh` builds in LIVE mode; without it, you get the static results viewer.
4. Open the Netlify site, paste the token into the "API key" box (bottom of the sidebar). Read-only views work without it; fault injection, attacks and config changes need it.
Security: the token protects every state-changing request; without it anyone with the URL could inject faults. The hosted version uses a worker *process* (no docker.sock), so it does not expose Docker control. State lives on the instance disk and resets on redeploy unless you attach a persistent disk at `/data`. Hosted timings are wall-clock on shared cloud CPU and are not the paper's simulator results.
Same container anywhere: `docker build -f deploy/Dockerfile.allinone -t tsd-allinone . && docker run -p 8000:8000 -e PORT=8000 tsd-allinone` (not executed in the build sandbox: the build and run steps use the same files that were tested as plain processes).
