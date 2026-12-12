"""Small shared helpers: persistent keep-alive JSON/HTTP client (stdlib only)."""
import http.client, json, threading, time


class HttpClient:
    def __init__(self, host: str, port: int, timeout: float = 2.0):
        self.host, self.port, self.timeout = host, port, timeout
        self.lock = threading.Lock(); self.conn = None

    def _c(self):
        if self.conn is None: self.conn = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
        return self.conn

    def call(self, method: str, path: str, body=None, timeout=None):
        data = json.dumps(body).encode() if body is not None else None
        with self.lock:
            for attempt in (0, 1):
                try:
                    c = self._c()
                    if timeout: c.timeout = timeout
                    c.request(method, path, body=data, headers={"Content-Type": "application/json"})
                    r = c.getresponse(); raw = r.read()
                    return r.status, (json.loads(raw) if raw else None)
                except Exception:
                    try: self.conn and self.conn.close()
                    except Exception: pass
                    self.conn = None
                    if attempt == 1: raise

    def get(self, path, **k): return self.call("GET", path, **k)
    def post(self, path, body=None, **k): return self.call("POST", path, body or {}, **k)

    def alive(self, path="/health") -> bool:
        try:
            s, _ = self.get(path); return s == 200
        except Exception: return False
