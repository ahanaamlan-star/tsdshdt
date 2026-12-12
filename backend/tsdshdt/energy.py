"""Energy: use Intel RAPL if readable; otherwise an explicitly-labelled CPU-time ESTIMATE (never reported as measured watts)."""
import os, time

RAPL = "/sys/class/powercap/intel-rapl:0/energy_uj"
ASSUMED_ACTIVE_W_PER_CORE = 10.0   # documented assumption for the estimate, not a measurement


def rapl_available() -> bool:
    try:
        with open(RAPL) as f: int(f.read()); return True
    except Exception: return False


class EnergyMeter:
    def __init__(self):
        self.rapl = rapl_available(); self.t0 = time.process_time(); self.e0 = self._read()
    def _read(self):
        try:
            with open(RAPL) as f: return int(f.read())
        except Exception: return None
    def stop(self) -> dict:
        cpu_s = time.process_time() - self.t0
        if self.rapl and self.e0 is not None and self._read() is not None:
            return {"joules": (self._read() - self.e0) / 1e6, "method": "RAPL (package, measured)", "cpu_s": cpu_s}
        return {"joules": cpu_s * ASSUMED_ACTIVE_W_PER_CORE, "method": f"ESTIMATE: process CPU-time x {ASSUMED_ACTIVE_W_PER_CORE} W/core (assumption, not measured)", "cpu_s": cpu_s}
