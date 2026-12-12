"""Transparent threshold anomaly detector + a clearly labelled comparison detector.
The LSTM comparison is NOT implemented here (no deep-learning runtime in the build environment);
`LSTMDetector` raises NotAvailable so experiments report NOT RUN instead of faking it."""
from __future__ import annotations
from dataclasses import dataclass
import numpy as np


def container_health(cpu, mem, err, net, rho=(0.3, 0.3, 0.2, 0.2)) -> float:
    """Hc = rho1(1-u_cpu)+rho2(1-u_mem)+rho3(1-err)+rho4*net  (all inputs in [0,1], weights sum to 1)."""
    return rho[0] * (1 - cpu) + rho[1] * (1 - mem) + rho[2] * (1 - err) + rho[3] * net


class ThresholdDetector:
    def __init__(self, theta=0.7, persistence=2, rho=(0.3, 0.3, 0.2, 0.2)):
        self.theta, self.k, self.rho, self.run = theta, persistence, rho, 0
    def step(self, cpu, mem, err, net) -> tuple[bool, float]:
        h = container_health(cpu, mem, err, net, self.rho)
        self.run = self.run + 1 if h < self.theta else 0
        return self.run >= self.k, h


class NotAvailable(RuntimeError): pass


class LSTMDetector:
    def __init__(self, *a, **k): raise NotAvailable("LSTM comparison not run: requires a deep-learning runtime and training on generated labelled traces; see README 'Optional modules'.")


class IsolationForestDetector:
    """Comparison detector (NOT an LSTM). Trained on fault-free traces only, scored on the same windows."""
    def __init__(self, seed=0):
        from sklearn.ensemble import IsolationForest
        self.m = IsolationForest(n_estimators=100, contamination="auto", random_state=seed)
    def fit(self, X): self.m.fit(np.asarray(X)); return self
    def predict(self, X): return (self.m.predict(np.asarray(X)) == -1)


def prf(tp, fp, fn):
    p = tp / (tp + fp) if tp + fp else float("nan")
    r = tp / (tp + fn) if tp + fn else float("nan")
    f = 2 * p * r / (p + r) if (p == p and r == r and p + r > 0) else float("nan")
    return p, r, f
