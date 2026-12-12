"""Event model. Events carry NO ground-truth label; labels live in evaluator.groundtruth."""
from __future__ import annotations
import hashlib, json
from dataclasses import dataclass, field
from typing import Optional

SCHEMA_VERSION = 1
REQUIRED_PAYLOAD = ("v", "rt", "er", "nw")  # value, response-time ms, error rate, network stability


def canonical(payload: dict) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def payload_hash(payload: dict) -> str:
    return hashlib.sha256(canonical(payload).encode()).hexdigest()[:16]


@dataclass
class Event:
    event_id: str
    device_id: str
    seq: int
    event_ts: float
    ingest_ts: float
    schema_version: int
    payload_hash: str
    payload: dict
    deps: Optional[list] = None      # [[device_id, seq], ...] causal dependencies
    pos: int = 0                     # durable log position, assigned by the log on append

    def to_json(self) -> dict:
        return {"event_id": self.event_id, "device_id": self.device_id, "seq": self.seq,
                "event_ts": self.event_ts, "ingest_ts": self.ingest_ts,
                "schema_version": self.schema_version, "payload_hash": self.payload_hash,
                "payload": self.payload, "deps": self.deps}

    @staticmethod
    def from_json(d: dict) -> "Event":
        return Event(d["event_id"], d["device_id"], int(d["seq"]), float(d["event_ts"]),
                     float(d.get("ingest_ts", 0.0)), int(d.get("schema_version", 0)),
                     d.get("payload_hash", ""), d.get("payload", {}), d.get("deps"), int(d.get("pos", 0)))


def make_event(device_id: str, seq: int, ts: float, payload: dict, deps=None, ingest_ts: float | None = None) -> Event:
    return Event(f"{device_id}:{seq}", device_id, seq, ts, ts if ingest_ts is None else ingest_ts,
                 SCHEMA_VERSION, payload_hash(payload), payload, deps)


def schema_errors(ev: Event) -> list[str]:
    errs = []
    if ev.schema_version != SCHEMA_VERSION: errs.append("BAD_SCHEMA_VERSION")
    if not isinstance(ev.payload, dict) or any(k not in ev.payload for k in REQUIRED_PAYLOAD): errs.append("BAD_SCHEMA")
    if ev.seq < 1: errs.append("BAD_SEQ")
    if ev.event_id != f"{ev.device_id}:{ev.seq}": errs.append("BAD_EVENT_ID")
    return errs


def hash_ok(ev: Event) -> bool:
    return payload_hash(ev.payload) == ev.payload_hash
