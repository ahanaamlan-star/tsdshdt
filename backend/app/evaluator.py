"""EVALUATOR (ground-truth side). Polls the simulator's hidden labels and scores the control plane's quarantine decisions.
The trust engine / ingress / recovery code never imports this module; labels flow only into evaluation outputs."""
import threading, time
from collections import defaultdict
from .common import HttpClient


class LiveEvaluator:
    def __init__(self, system, sim_host=None, sim_port=9300):
        self.sys, self.conf = system, defaultdict(int)
        self.cli = HttpClient(sim_host, sim_port, timeout=1.5) if sim_host else None
        self.intervals, self.t_epoch = {}, 0.0
        self.quarantined_ever, self.stop = set(), threading.Event()

    def start(self):
        if self.cli: threading.Thread(target=self.loop, daemon=True).start()

    def loop(self):
        while not self.stop.wait(5.0):
            try: self.sample()
            except Exception: pass

    def sample(self):
        s, gt = self.cli.get("/groundtruth")
        if s != 200: return
        now = time.time(); w = self.sys.cfg.trust.window_s
        for d in self.sys.zones:
            lab = "benign"
            for a, b, l in gt["intervals"].get(d, []):
                if a < now and b > now - w: lab = l if l in ("compromised", "replayer") else (lab if lab != "benign" else l)
            if lab == "recommender": continue
            pos, pred = lab in ("compromised", "replayer"), self.sys.qm.is_held(d)
            self.conf[("TP" if pred else "FN") if pos else ("FP" if pred else "TN")] += 1
            if pred: self.quarantined_ever.add(d)

    def report(self):
        c = self.conf; tp, fp, fn = c["TP"], c["FP"], c["FN"]
        p = tp / (tp + fp) if tp + fp else None; r = tp / (tp + fn) if tp + fn else None
        f1 = 2 * p * r / (p + r) if p and r else None
        return {"unit": "device x 5s window", "TP": c["TP"], "FP": c["FP"], "TN": c["TN"], "FN": c["FN"], "precision": p, "recall": r, "f1": f1, "note": "ground truth is read only here"}
