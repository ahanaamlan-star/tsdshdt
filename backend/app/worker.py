"""Digital-twin worker service (separate process/container). State lives in memory only; durability is provided by the
external ingress log + checkpoints. Exposes health/readiness, graceful shutdown, bounded fault-injection stress."""
import argparse, os, signal, threading, time
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
import uvicorn
from tsdshdt.twin import DTState
from tsdshdt.events import Event

app = FastAPI(title="TSD-SHDT DT worker")
S = {"state": None, "ready": False, "started": time.time(), "stress": None, "shutting_down": False, "zones": {}, "naive": False}
LOCK = threading.RLock()
MAX_STRESS_S, MAX_MEM_MB = 20.0, 256


def fresh():
    S["state"] = DTState(S["zones"], 200, 16, naive=S["naive"]); S["ready"] = True


class EventIn(BaseModel):
    event_id: str; device_id: str; seq: int; event_ts: float; ingest_ts: float = 0.0
    schema_version: int = 1; payload_hash: str = ""; payload: dict; deps: list | None = None; pos: int = 0


class Restore(BaseModel):
    snapshot: dict; naive: bool = False


class Stress(BaseModel):
    kind: str            # cpu | memory
    seconds: float = 5.0
    level: float = 0.8   # cpu busy fraction, or memory MB for kind=memory


class Zones(BaseModel):
    zones: dict; naive: bool = False


@app.on_event("startup")
def _startup():
    S["zones"] = {}; fresh()


@app.get("/health")
def health(): return {"status": "up", "uptime_s": time.time() - S["started"], "shutting_down": S["shutting_down"]}


@app.get("/ready")
def ready():
    if not S["ready"] or S["shutting_down"]: raise HTTPException(503, "not ready")
    return {"ready": True}


@app.post("/config")
def config(z: Zones):
    with LOCK: S["zones"], S["naive"] = z.zones, z.naive; fresh()
    return {"ok": True}


@app.post("/apply")
def apply(e: EventIn):
    with LOCK:
        if not S["ready"]: raise HTTPException(503, "not ready")
        ev = Event.from_json(e.model_dump()); r = S["state"].apply(ev)
        return {"status": r, "offset": S["state"].offsets.get(ev.device_id, 0)}


@app.get("/snapshot")
def snapshot():
    with LOCK: return S["state"].snapshot()


@app.post("/restore")
def restore(r: Restore):
    with LOCK:
        S["state"] = DTState.from_snapshot(r.snapshot, naive=r.naive); S["state"].zones = S["zones"] or S["state"].zones; S["ready"] = True
    return {"ok": True, "offsets": len(S["state"].offsets)}


@app.get("/offsets")
def offsets():
    with LOCK: return {"offsets": S["state"].offsets, "pending": S["state"].pending_count(), "skipped_gaps": S["state"].skipped_gaps}


@app.get("/invariants")
def invariants():
    with LOCK: return {"issues": S["state"].invariants()}


@app.post("/skip_gaps")
def skip_gaps(now: float | None = None, timeout: float = 0.0):
    with LOCK: return {"skipped": S["state"].skip_gaps(now=now, timeout=timeout)}


@app.post("/skip_gap")
def skip_gap(dev: str, upto: int, n: int):
    with LOCK: S["state"].skip_gap(dev, upto, n)
    return {"ok": True}


@app.post("/skip_to")
def skip_to(dev: str, seq: int):
    with LOCK: S["state"].skip_to(dev, seq)
    return {"ok": True}


@app.get("/state")
def state():
    with LOCK:
        st = S["state"]
        return {"n_applied": st.n_applied, "devices": len(st.offsets), "zone_means": st.zone_means(), "hash": st.state_hash(),
                "pending": st.pending_count(), "dup_suppressed": st.dup_suppressed, "skipped_gaps": st.skipped_gaps, "offsets": st.offsets}


@app.post("/stress")
def stress(s: Stress):
    """Bounded and reversible: <=20 s, CPU <=90% of ONE core, memory <=256 MB; self-terminates."""
    if s.kind not in ("cpu", "memory"): raise HTTPException(400, "kind must be cpu|memory")
    secs = min(max(s.seconds, 0.1), MAX_STRESS_S)
    S["stress"] = {"kind": s.kind, "until": time.time() + secs}

    def burn():
        end = time.time() + secs
        if s.kind == "cpu":
            frac = min(max(s.level, 0.05), 0.9)
            while time.time() < end:
                t = time.time()
                while time.time() - t < 0.1 * frac: pass
                time.sleep(0.1 * (1 - frac))
        else:
            blob = bytearray(int(min(max(s.level, 1), MAX_MEM_MB)) * 1024 * 1024)
            for i in range(0, len(blob), 4096): blob[i] = 1
            while time.time() < end: time.sleep(0.1)
            del blob
        S["stress"] = None
    threading.Thread(target=burn, daemon=True).start()
    return {"ok": True, "seconds": secs}


@app.get("/runtime")
def runtime():
    import resource
    return {"rss_mb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, "cpu_s": time.process_time(), "stress": S["stress"]}


@app.post("/shutdown")
def shutdown():
    S["shutting_down"] = True; S["ready"] = False
    threading.Thread(target=lambda: (time.sleep(0.2), os.kill(os.getpid(), signal.SIGTERM)), daemon=True).start()
    return {"ok": True}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--host", default="127.0.0.1"); ap.add_argument("--port", type=int, default=9100)
    a = ap.parse_args(); uvicorn.run(app, host=a.host, port=a.port, log_level="warning")
