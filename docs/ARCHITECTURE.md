# Architecture

## Data path
sensor-simulator → MQTT (QoS 1, persistent session) → **ingress** (schema, hash, duplicate / ID-conflict / stale-replay checks, sequence-gap detection, plausibility vs zone median/MAD; the event is committed to the SQLite WAL log *before* it is acknowledged) → trust admission (admit / quarantine) → **DT worker** (separate container or OS process, applies events to the twin state, exposes `/health`, `/state`, bounded `/stress`).

## Control plane
* **Trust engine** (`tsdshdt/trust.py`): direct (time-decayed history) + indirect (recommenders weighted by previous-window trust × credibility, share capped at 35 %, trimmed mean) + contextual (sigmoid); cold-start prior 0.5; quarantine with hysteresis and manual release. Thresholds 0.7 / 0.4 are demonstrator defaults.
* **Checkpoint manager**: sha256, atomic write + fsync, retention, fallback to the newest valid checkpoint, kept outside the worker container.
* **Recovery orchestrator** state machine: NORMAL → SUSPECTED → ISOLATING → CHECKPOINT_SELECT → RESTORING → REPLAYING → VERIFYING → RECOVERED, with DEGRADED and FAILED. Illegal transitions raise.
* **Replay engine**: per-device FIFO and cross-device dependencies are hard constraints; trust/urgency/age priority (0.5/0.35/0.15) only reorders causally-ready stream heads. Recent gaps are handed to the live path; stale ones are skipped after a timeout (counted).
* **Healer**: `ProcessRuntime` (local) or `DockerRuntime` (Engine API over the socket, allow-listed to container `tsd-dt-worker` and verbs start/kill/stop/restart/inspect).

## Ground-truth isolation
Attack labels exist only in `tsdshdt/evaluator/groundtruth.py` and the simulator. An AST test (`test_groundtruth_isolation.py`) fails if control-plane modules import them.

## Two execution modes
1. **Virtual-clock simulator** (`tsdshdt/sim.py`) drives the real library code; only probe/restart/restore/replay durations are modelled (`CostCfg`).
2. **Live stack** (`backend/app`): real MQTT, real worker process/container, wall-clock timing.

## Ablation ladder
A0 restart-only · A1 +checkpoint · A2 +durable replay · A3 +trust admission/scheduling · A4 +micro-healing · A5 +threshold detection & degradation. A0 is not SF-DTM.
