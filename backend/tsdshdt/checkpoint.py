"""Versioned, checksummed checkpoints stored OUTSIDE the worker (separate directory / volume)."""
from __future__ import annotations
import hashlib, json, os, time
from dataclasses import dataclass


@dataclass
class CheckpointMeta:
    version: int
    created: float          # (virtual or wall) time of capture
    path: str
    sha256: str
    size: int
    capture_ms: float       # measured wall-clock capture+write duration
    low_pos: int            # lowest log position still needed for replay
    offsets: dict
    meta: dict


class CheckpointManager:
    def __init__(self, directory: str, retain: int = 3):
        self.dir, self.retain = directory, retain
        os.makedirs(directory, exist_ok=True)
        self.items: list[CheckpointMeta] = []
        self.version = 0
        self.last_restore_ms = 0.0
        self.stats = {"captures": 0, "bytes": 0, "capture_ms": []}
        self._scan()

    def _scan(self):
        for fn in sorted(os.listdir(self.dir)):
            if fn.startswith("chk_") and fn.endswith(".json"):
                try:
                    with open(os.path.join(self.dir, fn)) as f: d = json.load(f)
                    m = d["header"]; self.items.append(CheckpointMeta(m["version"], m["created"], os.path.join(self.dir, fn), m["sha256"], os.path.getsize(os.path.join(self.dir, fn)), 0.0, m["low_pos"], m["offsets"], m["meta"]))
                    self.version = max(self.version, m["version"])
                except Exception: pass

    @staticmethod
    def _digest(body: dict) -> str:
        return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def capture(self, state_snapshot: dict, now: float, meta: dict | None = None) -> CheckpointMeta:
        t0 = time.perf_counter()
        self.version += 1
        pos = state_snapshot.get("pos", {})
        low = min(pos.values()) if pos else 0
        body = {"state": state_snapshot, "schema": 1}
        sha = self._digest(body)
        header = {"version": self.version, "created": now, "sha256": sha, "schema": 1, "low_pos": low,
                  "offsets": dict(state_snapshot.get("offsets", {})), "meta": meta or {}}
        path = os.path.join(self.dir, f"chk_{self.version:08d}.json")
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"header": header, "body": body}, f, separators=(",", ":")); f.flush(); os.fsync(f.fileno())
        os.replace(tmp, path)
        ms = (time.perf_counter() - t0) * 1000
        m = CheckpointMeta(self.version, now, path, sha, os.path.getsize(path), ms, low, header["offsets"], header["meta"])
        self.items.append(m)
        self.stats["captures"] += 1; self.stats["bytes"] += m.size; self.stats["capture_ms"].append(ms)
        while len(self.items) > self.retain:
            old = self.items.pop(0)
            try: os.remove(old.path)
            except OSError: pass
        return m

    def load_valid(self, m: CheckpointMeta):
        """Return (state_snapshot, restore_ms) if checksum + schema verify, else (None, 0)."""
        t0 = time.perf_counter()
        try:
            with open(m.path) as f: d = json.load(f)
            if d["header"]["sha256"] != self._digest(d["body"]) or d["body"].get("schema") != 1: return None, 0.0
            snap = d["body"]["state"]
        except Exception: return None, 0.0
        ms = (time.perf_counter() - t0) * 1000; self.last_restore_ms = ms
        return snap, ms

    def latest_valid(self, skip_log: list | None = None):
        """Select newest checkpoint that verifies; fall back to older ones on corruption."""
        for m in reversed(self.items):
            snap, ms = self.load_valid(m)
            if snap is not None: return m, snap, ms
            if skip_log is not None: skip_log.append({"version": m.version, "reason": "CHECKSUM_OR_SCHEMA_FAIL"})
        return None, None, 0.0

    def corrupt(self, m: CheckpointMeta):
        """Test/experiment hook: flip bytes inside a checkpoint file."""
        with open(m.path, "r+") as f:
            s = f.read(); f.seek(0); f.write(s.replace('"n_applied":', '"n_applied": 7', 1) if '"n_applied":' in s else s[:-5] + "XXXXX}"); f.truncate()
