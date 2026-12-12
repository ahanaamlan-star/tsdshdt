# API reference (generated from the running FastAPI app)

Interactive docs when the backend runs: `/docs`. Machine-readable: `openapi.json` in this folder.

| Method | Path | Summary |
|---|---|---|
| GET | `/api/alerts` | Alerts |
| POST | `/api/attacks` | Attacks |
| POST | `/api/checkpoint` | Ckpt Now |
| GET | `/api/checkpoints` | Ckpts |
| POST | `/api/config` | Set Cfg |
| GET | `/api/config/snapshot` | Cfg Snapshot |
| GET | `/api/configs` | Configs |
| GET | `/api/devices` | Devices |
| GET | `/api/dt/state` | Dt State |
| GET | `/api/evaluator` | Evaluator |
| GET | `/api/events/recent` | Recent |
| POST | `/api/experiments/run` | Run Exp |
| GET | `/api/experiments/status` | Exp Status |
| GET | `/api/export/events.jsonl` | Export Events |
| GET | `/api/export/{name}` | Export |
| GET | `/api/health` | Health |
| GET | `/api/quarantine` | Quarantine |
| POST | `/api/quarantine/{device}/release` | Release |
| GET | `/api/ready` | Ready |
| POST | `/api/recover` | Recover |
| GET | `/api/recovery/runs` | Runs |
| GET | `/api/recovery/timeline` | Timeline |
| GET | `/api/results` | Results |
| GET | `/api/results/file` | Result File |
| POST | `/api/scenarios` | Scenario |
| GET | `/api/status` | Status |
| GET | `/api/stream` | Stream |
| GET | `/api/telemetry` | Telemetry |
| GET | `/api/trust/thresholds` | Thr |

Security: fault-injection, scenario and attack names are validated against fixed allow-lists; no endpoint accepts a container name or shell command; results files are served with a path-traversal guard.