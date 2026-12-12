"""FastAPI backend: durable ingress (MQTT), trust engine, checkpoint manager, recovery orchestrator, healer, REST + SSE API."""
import asyncio, csv, io, json, os, subprocess, sys, threading, time
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import StreamingResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from tsdshdt.config import load_config, to_dict, FEATURES, DESCRIPTIONS
from .common import HttpClient
from .pipeline import LiveSystem
from .evaluator import LiveEvaluator

SCENARIOS = {"kill_worker", "restart_worker", "cpu_overload", "memory_pressure", "partition"}
SIM_CONTROLS = {"normal", "single", "collusion", "badmouth", "onoff", "highcompromised", "replay", "poison", "none"}
RESULTS_DIR = os.environ.get("TSD_RESULTS_DIR", os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "RESULTS"))

ctx: dict = {"sys": None, "eval": None, "exp": None, "sim": None}


class ScenarioReq(BaseModel):
    kind: str
    seconds: float = Field(10, ge=1, le=120)
    mb: float = Field(200, ge=1, le=256)
    level: float = Field(0.9, ge=0.05, le=0.9)


class AttackReq(BaseModel):
    mode: str
    fraction: float = Field(0.2, ge=0.0, le=0.4)
    intensity: float = Field(6.0, ge=0.5, le=12.0)
    dup_rate: float = Field(0.01, ge=0, le=0.3)
    delay_rate: float = Field(0.01, ge=0, le=0.3)


class ConfigReq(BaseModel):
    name: str


class ExpReq(BaseModel):
    suite: str = "ablation"
    seeds: int = Field(10, ge=1, le=100)


def build_system(data_dir=None, cfg_path=None, runtime=None, config_name=None, with_mqtt=True):
    cfg = load_config(cfg_path or os.environ.get("TSD_CONFIG"))
    n, zs = cfg.sim.n_devices, cfg.sim.zone_size
    devices = [f"d{i:04d}" for i in range(n)]
    zones = {d: f"z{i // zs}" for i, d in enumerate(devices)}
    neigh = {d: [e for e in devices if zones[e] == zones[d] and e != d] for d in devices}
    s = LiveSystem(cfg, data_dir or os.environ.get("TSD_DATA_DIR", "./data"), zones, neigh, config_name or os.environ.get("TSD_CONFIG_NAME", "A5"), runtime)
    if with_mqtt and os.environ.get("TSD_MQTT_HOST"):
        from .mqtt_ingress import MqttIngress
        m = MqttIngress(s, os.environ["TSD_MQTT_HOST"], int(os.environ.get("TSD_MQTT_PORT", "1883")))
        ctx["mqtt_ok"] = m.start()
    s.start_threads()
    return s


def create_app(system=None) -> FastAPI:
    app = FastAPI(title="TSD-SHDT backend", version="0.1.0")
    origins = [o.strip() for o in os.environ.get("TSD_CORS_ORIGINS", "*").split(",") if o.strip()]
    app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["*"], allow_headers=["*"])
    token = os.environ.get("TSD_API_TOKEN")   # optional: when set, every state-changing (non-GET) request needs header X-API-Key
    if token:
        from starlette.responses import JSONResponse as _J
        import hmac
        @app.middleware("http")
        async def _auth(request, call_next):
            if request.method not in ("GET", "HEAD", "OPTIONS") and not hmac.compare_digest(request.headers.get("x-api-key", ""), token):
                return _J({"detail": "missing or wrong X-API-Key (this deployment protects state-changing actions)"}, status_code=401)
            return await call_next(request)

    @app.on_event("startup")
    def _start():
        if system is not None: ctx["sys"] = system
        elif ctx["sys"] is None: ctx["sys"] = build_system()
        sim_host = os.environ.get("TSD_SIM_HOST")
        if sim_host:
            ctx["sim"] = HttpClient(sim_host, int(os.environ.get("TSD_SIM_PORT", "9300")), timeout=15.0)
            ctx["eval"] = LiveEvaluator(ctx["sys"], sim_host, int(os.environ.get("TSD_SIM_PORT", "9300"))); ctx["eval"].start()

    def S():
        if ctx["sys"] is None: raise HTTPException(503, "system not started")
        return ctx["sys"]

    @app.get("/api/health")
    def health(): return {"status": "ok", "time": time.time()}

    @app.get("/api/ready")
    def ready():
        s = S()
        if not s.ready: raise HTTPException(503, "dt worker not ready / recovering")
        return {"ready": True}

    @app.get("/api/status")
    def status(): return S().status()

    @app.get("/api/configs")
    def configs(): return [{"name": k, "features": v, "description": DESCRIPTIONS[k]} for k, v in FEATURES.items()]

    @app.post("/api/config")
    def set_cfg(r: ConfigReq):
        try: S().set_config(r.name)
        except ValueError: raise HTTPException(400, f"unknown config {r.name}; choose from {list(FEATURES)}")
        return S().status()

    @app.get("/api/config/snapshot")
    def cfg_snapshot(): return to_dict(S().cfg)

    @app.get("/api/dt/state")
    def dt_state():
        s = S()
        try: st = s.client.get("/state")[1]
        except Exception: raise HTTPException(503, "worker unreachable")
        st.pop("offsets", None); return st

    @app.get("/api/devices")
    def devices():
        s = S(); rows = []
        for d, z in s.zones.items():
            r = s.trust_rows.get(d)
            rows.append({"device": d, "zone": z, "quarantined": s.qm.is_held(d), "last_seq": s.ingress.last_seq.get(d, 0),
                         **({"td": r.td, "tid": r.tid, "tc": r.tc, "teff": r.teff, "score": r.decision_score, "confidence": r.confidence, "cold_start": r.cold_start, "reasons": r.reasons, "evidence": r.evidence} if r else {})})
        return rows

    @app.get("/api/trust/thresholds")
    def thr():
        t = S().cfg.trust; return {"theta_high": t.theta_high, "theta_low": t.theta_low, "label": "demonstrator defaults; NOT calibrated until experiments.calibrate is run", "omega": t.omega, "alpha": t.alpha, "aggregation": t.aggregation}

    @app.get("/api/quarantine")
    def quarantine():
        s = S(); return {"held": sorted(s.qm.held), "log": s.qm.log[-100:]}

    @app.post("/api/quarantine/{device}/release")
    def release(device: str):
        s = S()
        if device not in s.zones: raise HTTPException(404, "unknown device")
        s.release(device); return {"released": device}

    @app.get("/api/events/recent")
    def recent(limit: int = Query(50, le=200)): return list(S().recent_events)[-limit:]

    @app.get("/api/alerts")
    def alerts(): return list(S().alerts)

    @app.get("/api/telemetry")
    def telemetry(): return list(S().telemetry)

    @app.get("/api/checkpoints")
    def ckpts():
        s = S(); return [{"version": m.version, "created": m.created, "size_bytes": m.size, "capture_ms": m.capture_ms, "sha256": m.sha256[:12], "offsets_devices": len(m.offsets), "urgent": m.meta.get("urgent")} for m in s.ckpt.items]

    @app.get("/api/recovery/runs")
    def runs():
        s = S(); out = []
        for o in s.orch.outcomes:
            r = o.replay
            out.append({"fault": o.fault, "t_inject": o.t_inject, "t_detect": o.t_detect, "t_recovered": o.t_recovered if o.t_recovered == o.t_recovered else None, "outcome": o.outcome,
                        "mttr_s": o.mttr if o.t_recovered == o.t_recovered else None, "ckpt_version": o.ckpt_version, "ckpt_age_s": o.ckpt_age_s if o.ckpt_age_s == o.ckpt_age_s else None,
                        "fallbacks": o.fallbacks, "restore_ms": o.restore_ms, "verify_issues": o.verify_issues, "mechanism": o.mechanism,
                        "replay": ({"eligible": r.eligible, "applied": r.applied, "duplicate_suppressed": r.duplicate_suppressed, "held_quarantine": r.held_quarantine,
                                    "expired_retention": r.expired_retention, "expired_deadline": r.expired_deadline, "unrecoverable_gaps": r.unrecoverable_gaps,
                                    "handed_over": r.handed_over, "duration_s": r.duration_s, "success_rate": r.success_rate} if r else None)})
        return out

    @app.get("/api/recovery/timeline")
    def timeline(): return list(S().timeline)

    @app.post("/api/scenarios")
    def scenario(r: ScenarioReq):
        if r.kind not in SCENARIOS: raise HTTPException(400, f"scenario must be one of {sorted(SCENARIOS)}")
        try: return S().inject(r.kind, r.model_dump())
        except Exception as e: raise HTTPException(500, str(e))

    @app.post("/api/attacks")
    def attacks(r: AttackReq):
        if r.mode not in SIM_CONTROLS: raise HTTPException(400, f"mode must be one of {sorted(SIM_CONTROLS)}")
        if ctx["sim"] is None: raise HTTPException(503, "sensor simulator not configured (TSD_SIM_HOST)")
        s, j = ctx["sim"].post("/control", r.model_dump()); return j

    @app.get("/api/evaluator")
    def evaluator():
        if ctx["eval"] is None: return {"available": False, "note": "no simulator configured; ground-truth evaluator inactive"}
        return {"available": True, **ctx["eval"].report()}

    @app.post("/api/checkpoint")
    def ckpt_now():
        m = S().checkpoint_now(); 
        if not m: raise HTTPException(409, "checkpoint not possible now")
        return {"version": m.version, "size_bytes": m.size, "capture_ms": m.capture_ms}

    @app.post("/api/recover")
    def recover():
        out = S().recover_now(None, "manual")
        if out is None: raise HTTPException(409, "recovery already in progress")
        return {"outcome": out.outcome, "mttr_s": out.mttr}

    # ---------- experiments / results ----------
    @app.post("/api/experiments/run")
    def run_exp(r: ExpReq):
        if ctx["exp"] and ctx["exp"]["proc"].poll() is None: raise HTTPException(409, "an experiment is already running")
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        out = os.path.join(RESULTS_DIR, f"ui_{r.suite}_{int(time.time())}"); os.makedirs(out, exist_ok=True)
        cmd = [sys.executable, "-m", "experiments.run", "--suite", r.suite, "--seeds", str(r.seeds), "--out", out]
        log = open(os.path.join(out, "run.log"), "w")
        p = subprocess.Popen(cmd, cwd=root, stdout=log, stderr=subprocess.STDOUT, env=dict(os.environ, PYTHONPATH=os.path.join(root, "backend")))
        ctx["exp"] = {"proc": p, "out": out, "suite": r.suite, "seeds": r.seeds, "started": time.time(), "cmd": " ".join(cmd)}
        return {"started": True, "out": out, "cmd": ctx["exp"]["cmd"]}

    @app.get("/api/experiments/status")
    def exp_status():
        e = ctx["exp"]
        if not e: return {"running": False}
        prog = os.path.join(e["out"], "progress.json"); pj = json.load(open(prog)) if os.path.exists(prog) else {}
        return {"running": e["proc"].poll() is None, "returncode": e["proc"].poll(), "out": e["out"], "suite": e["suite"], "progress": pj, "elapsed_s": time.time() - e["started"]}

    @app.get("/api/results")
    def results():
        out = []
        if os.path.isdir(RESULTS_DIR):
            for root, _, files in os.walk(RESULTS_DIR):
                if "summary.json" in files:
                    try: out.append({"dir": os.path.relpath(root, RESULTS_DIR), **json.load(open(os.path.join(root, "summary.json")))})
                    except Exception: pass
        return out

    @app.get("/api/results/file")
    def result_file(path: str):
        full = os.path.realpath(os.path.join(RESULTS_DIR, path))
        if not full.startswith(os.path.realpath(RESULTS_DIR)) or not os.path.isfile(full): raise HTTPException(404, "not found")
        return PlainTextResponse(open(full).read())

    # ---------- exports ----------
    @app.get("/api/export/events.jsonl")
    def export_events():
        s = S()
        def gen():
            for e in s.log.all_ok(): yield json.dumps(e.to_json() | {"pos": e.pos}) + "\n"
        return StreamingResponse(gen(), media_type="application/x-ndjson")

    @app.get("/api/export/{name}")
    def export(name: str):
        s = S(); tables = {"trust": "trust_snapshots", "transitions": "transitions", "checkpoints": "checkpoints", "recovery_runs": "recovery_runs", "scenarios": "scenarios", "metrics": "metrics"}
        if name == "config": return JSONResponse(to_dict(s.cfg))
        if name not in tables: raise HTTPException(404, f"unknown export; choose {list(tables)+['config','events.jsonl']}")
        rows = s.log.query(f"SELECT * FROM {tables[name]} ORDER BY id DESC LIMIT 20000")
        buf = io.StringIO()
        if rows:
            w = csv.DictWriter(buf, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
        return PlainTextResponse(buf.getvalue(), media_type="text/csv")

    @app.get("/api/stream")
    async def stream():
        async def gen():
            while True:
                try: payload = await asyncio.get_event_loop().run_in_executor(None, S().status)
                except Exception as e: payload = {"error": str(e)}
                yield f"data: {json.dumps(payload, default=str)}\n\n"; await asyncio.sleep(1.0)
        return StreamingResponse(gen(), media_type="text/event-stream")

    static = os.environ.get("TSD_STATIC")
    if static and os.path.isdir(static): app.mount("/", StaticFiles(directory=static, html=True), name="ui")
    return app


app = create_app()
