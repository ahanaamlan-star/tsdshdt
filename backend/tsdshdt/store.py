"""Durable event log + metadata store. MemoryEventLog (virtual-clock simulator) and SqlEventLog (service) share one API."""
from __future__ import annotations
import bisect, json, threading, time
from collections import defaultdict
from .events import Event


class MemoryEventLog:
    def __init__(self):
        self.by_id: dict[str, tuple[Event, str]] = {}
        self.by_dev: dict[str, list[Event]] = defaultdict(list)   # sorted by seq
        self.order: list[Event] = []
        self.next_pos = 1
        self.dups = 0

    def append(self, ev: Event, status: str = "ok"):
        if ev.event_id in self.by_id: self.dups += 1; return None, False
        ev.pos = self.next_pos; self.next_pos += 1
        self.by_id[ev.event_id] = (ev, status); self.order.append(ev)
        if status == "ok":
            lst = self.by_dev[ev.device_id]
            if not lst or lst[-1].seq < ev.seq: lst.append(ev)
            else: bisect.insort(lst, ev, key=lambda e: e.seq)
        return ev.pos, True

    def get(self, event_id): return self.by_id.get(event_id, (None, None))[0]
    def set_status(self, event_id, status):
        ev, _ = self.by_id[event_id]; self.by_id[event_id] = (ev, status)
    def read_after(self, offsets: dict[str, int], lo_pos: int = 0) -> list[Event]:
        out = []
        for d, lst in self.by_dev.items():
            i = bisect.bisect_right(lst, offsets.get(d, 0), key=lambda e: e.seq)
            out.extend(e for e in lst[i:] if e.pos > lo_pos)
        out.sort(key=lambda e: e.pos); return out
    def counts(self) -> dict:
        c: dict[str, int] = defaultdict(int)
        for _, st in self.by_id.values(): c[st] += 1
        c["duplicates"] = self.dups; c["total"] = len(self.by_id); return dict(c)
    def last_pos(self): return self.next_pos - 1
    def all_ok(self): return [e for e, st in self.by_id.values() if st == "ok"]


MIGRATIONS = [
    ("001_core", """
    CREATE TABLE IF NOT EXISTS events(event_id TEXT PRIMARY KEY, pos INTEGER UNIQUE, device_id TEXT, seq INTEGER, event_ts REAL,
        ingest_ts REAL, schema_version INTEGER, payload_hash TEXT, payload TEXT, deps TEXT, status TEXT);
    CREATE INDEX IF NOT EXISTS ix_events_dev_seq ON events(device_id, seq);
    CREATE INDEX IF NOT EXISTS ix_events_pos ON events(pos);
    CREATE TABLE IF NOT EXISTS devices(device_id TEXT PRIMARY KEY, zone TEXT, first_seen REAL, last_seen REAL);
    CREATE TABLE IF NOT EXISTS trust_snapshots(id INTEGER PRIMARY KEY AUTOINCREMENT, t REAL, device_id TEXT, td REAL, tid REAL, tc REAL, teff REAL,
        decision_score REAL, reasons TEXT, evidence TEXT);
    CREATE TABLE IF NOT EXISTS checkpoints(id INTEGER PRIMARY KEY AUTOINCREMENT, created REAL, path TEXT, sha256 TEXT, size_bytes INTEGER,
        capture_ms REAL, restore_ms REAL, valid INTEGER, offsets TEXT, meta TEXT);
    CREATE TABLE IF NOT EXISTS recovery_runs(id INTEGER PRIMARY KEY AUTOINCREMENT, started REAL, ended REAL, config TEXT, outcome TEXT, summary TEXT);
    CREATE TABLE IF NOT EXISTS transitions(id INTEGER PRIMARY KEY AUTOINCREMENT, run_id INTEGER, t REAL, from_state TEXT, to_state TEXT, trigger TEXT, decision TEXT);
    CREATE TABLE IF NOT EXISTS scenarios(id INTEGER PRIMARY KEY AUTOINCREMENT, t REAL, kind TEXT, params TEXT, status TEXT);
    CREATE TABLE IF NOT EXISTS experiment_configs(id TEXT PRIMARY KEY, created REAL, config TEXT);
    CREATE TABLE IF NOT EXISTS metrics(id INTEGER PRIMARY KEY AUTOINCREMENT, t REAL, name TEXT, value REAL, labels TEXT);
    """),
]


class SqlEventLog:
    """SQLite (WAL) durable log: append() commits before returning, i.e. before the ingress acknowledges durable acceptance."""
    def __init__(self, path: str):
        import sqlalchemy as sa
        self.sa = sa
        self.eng = sa.create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
        self.lock = threading.RLock()
        with self.eng.begin() as c:
            c.exec_driver_sql("PRAGMA journal_mode=WAL"); c.exec_driver_sql("PRAGMA synchronous=NORMAL")
            c.exec_driver_sql("CREATE TABLE IF NOT EXISTS schema_version(name TEXT PRIMARY KEY, applied REAL)")
            done = {r[0] for r in c.exec_driver_sql("SELECT name FROM schema_version")}
            for name, ddl in MIGRATIONS:
                if name in done: continue
                for stmt in [s for s in ddl.split(";") if s.strip()]: c.exec_driver_sql(stmt)
                c.exec_driver_sql("INSERT INTO schema_version VALUES(?,?)", (name, time.time()))
        self.dups = 0

    def append(self, ev: Event, status: str = "ok"):
        with self.lock, self.eng.begin() as c:
            try:
                r = c.exec_driver_sql("SELECT COALESCE(MAX(pos),0)+1 FROM events").fetchone()[0]
                c.exec_driver_sql("INSERT INTO events VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (ev.event_id, r, ev.device_id, ev.seq, ev.event_ts, ev.ingest_ts, ev.schema_version, ev.payload_hash,
                     json.dumps(ev.payload), json.dumps(ev.deps), status))
                ev.pos = r; return r, True
            except self.sa.exc.IntegrityError:
                self.dups += 1; return None, False

    def _row(self, r) -> Event:
        return Event(r[0], r[2], r[3], r[4], r[5], r[6], r[7], json.loads(r[8]), json.loads(r[9]), r[1])

    def get(self, event_id):
        with self.eng.connect() as c:
            r = c.exec_driver_sql("SELECT * FROM events WHERE event_id=?", (event_id,)).fetchone()
        return self._row(r) if r else None

    def set_status(self, event_id, status):
        with self.lock, self.eng.begin() as c: c.exec_driver_sql("UPDATE events SET status=? WHERE event_id=?", (status, event_id))

    def read_after(self, offsets, lo_pos=0):
        with self.eng.connect() as c:
            rows = c.exec_driver_sql("SELECT * FROM events WHERE status='ok' AND pos>? ORDER BY pos", (lo_pos,)).fetchall()
        return [self._row(r) for r in rows if r[3] > offsets.get(r[2], 0)]

    def counts(self):
        with self.eng.connect() as c:
            d = {r[0]: r[1] for r in c.exec_driver_sql("SELECT status, COUNT(*) FROM events GROUP BY status")}
        d["duplicates"] = self.dups; d["total"] = sum(v for k, v in d.items() if k != "duplicates"); return d

    def last_pos(self):
        with self.eng.connect() as c: return c.exec_driver_sql("SELECT COALESCE(MAX(pos),0) FROM events").fetchone()[0]

    def all_ok(self):
        with self.eng.connect() as c: return [self._row(r) for r in c.exec_driver_sql("SELECT * FROM events WHERE status='ok' ORDER BY pos")]

    # generic metadata helpers
    def insert(self, table: str, **cols):
        keys = ",".join(cols); q = ",".join("?" * len(cols))
        with self.lock, self.eng.begin() as c:
            return c.exec_driver_sql(f"INSERT INTO {table}({keys}) VALUES({q})", tuple(json.dumps(v) if isinstance(v, (dict, list)) else v for v in cols.values())).lastrowid

    def query(self, sql: str, params=()):
        with self.eng.connect() as c:
            r = c.exec_driver_sql(sql, params); cols = list(r.keys()); return [dict(zip(cols, row)) for row in r.fetchall()]
