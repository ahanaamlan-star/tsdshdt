"""Container/process runtimes for the DT worker + health manager.

SECURITY: DockerRuntime talks to the Docker Engine API over /var/run/docker.sock. Mounting that socket into a container
grants root-equivalent control of the host. It is acceptable ONLY for a local, isolated development machine. The runtime
below hard-codes an allowlist of container names and verbs (restart/stop/start/inspect/kill) and never accepts a container
name or command from the UI/API."""
import http.client, json, os, signal, socket, subprocess, sys, time
from .common import HttpClient

ALLOWED_CONTAINERS = {"tsd-dt-worker"}          # explicit allowlist: only the DT worker may be controlled
ALLOWED_VERBS = {"restart", "stop", "start", "kill", "inspect"}


class ProcessRuntime:
    """Local fallback: the worker is a real separate OS process (killable with SIGKILL)."""
    kind = "process"

    def __init__(self, port=9100, python=None):
        self.port, self.proc, self.python = port, None, python or sys.executable
        self.client = HttpClient("127.0.0.1", port, timeout=1.0)
        self.starts = 0

    def start(self):
        if self.proc and self.proc.poll() is None: return
        env = dict(os.environ); env["PYTHONPATH"] = os.path.dirname(os.path.dirname(os.path.abspath(__file__))) + os.pathsep + env.get("PYTHONPATH", "")
        self.proc = subprocess.Popen([self.python, "-m", "app.worker", "--port", str(self.port)], env=env,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        self.starts += 1
        self.client.conn = None

    def kill(self):
        if self.proc and self.proc.poll() is None:
            self.proc.send_signal(signal.SIGKILL); self.proc.wait(timeout=5)

    def stop(self):
        self.kill()

    def restart(self):
        self.kill(); self.start()

    def running(self) -> bool: return bool(self.proc and self.proc.poll() is None)


class _UnixConn(http.client.HTTPConnection):
    def __init__(self, path): super().__init__("localhost", timeout=30); self.path = path
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); self.sock.settimeout(30); self.sock.connect(self.path)


class DockerRuntime:
    """Docker Engine API client restricted to ALLOWED_CONTAINERS / ALLOWED_VERBS. Exercised against a real local daemon with a stand-in
    container (start/kill/restart/stop/inspect, allow-list); NOT run inside the full Compose stack - see README."""
    kind = "docker"

    def __init__(self, container="tsd-dt-worker", host="dt-worker", port=9100, sock="/var/run/docker.sock"):
        if container not in ALLOWED_CONTAINERS: raise ValueError(f"container {container!r} not in allowlist")
        self.container, self.sock = container, sock
        self.client = HttpClient(host, port, timeout=1.0); self.starts = 0

    def _api(self, verb, method="POST"):
        if verb not in ALLOWED_VERBS: raise PermissionError(verb)
        c = _UnixConn(self.sock)
        path = f"/containers/{self.container}/json" if verb == "inspect" else f"/containers/{self.container}/{verb}"
        if verb in ("stop", "restart"): path += "?t=2"   # short SIGTERM grace period, then SIGKILL: keeps recovery time bounded
        c.request("GET" if verb == "inspect" else method, path); r = c.getresponse(); body = r.read(); c.close()
        return r.status, (json.loads(body) if body and r.status == 200 and verb == "inspect" else None)

    def start(self): self._api("start"); self.starts += 1
    def kill(self): self._api("kill")
    def stop(self): self._api("stop")
    def restart(self): self._api("restart"); self.starts += 1
    def running(self) -> bool:
        s, j = self._api("inspect"); return bool(j and j.get("State", {}).get("Running"))


def make_runtime(kind: str | None = None):
    kind = kind or os.environ.get("TSD_RUNTIME", "process")
    if kind == "docker":
        return DockerRuntime(host=os.environ.get("TSD_WORKER_HOST", "dt-worker"), port=int(os.environ.get("TSD_WORKER_PORT", "9100")))
    return ProcessRuntime(port=int(os.environ.get("TSD_WORKER_PORT", "9100")))
