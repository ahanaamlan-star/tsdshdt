"""Hidden ground truth. Used ONLY by the evaluator / experiment runner and the simulated devices' own behaviour.
Control-plane modules (trust, ingress, replay, recovery, healer) must never import this module."""
from __future__ import annotations
from dataclasses import dataclass, field

BENIGN, COMPROMISED, RECOMMENDER, REPLAYER = "benign", "compromised", "recommender", "replayer"


@dataclass
class GroundTruth:
    intervals: dict = field(default_factory=dict)       # device -> [(t0, t1, label)]
    faults: list = field(default_factory=list)          # injected faults (type, t, params)
    poison_ids: set = field(default_factory=set)        # event_ids that carry poisoned payloads
    benign_ids: set = field(default_factory=set)        # event_ids that are legitimate benign data

    def label_at(self, dev: str, t: float) -> str:
        for t0, t1, lab in self.intervals.get(dev, []):
            if t0 <= t < t1: return lab
        return BENIGN

    def label_in(self, dev: str, t0: float, t1: float) -> str:
        """Label of a device over [t0,t1): attacker if any attack interval overlaps."""
        best = BENIGN
        for a, b, lab in self.intervals.get(dev, []):
            if a < t1 and b > t0:
                if lab == COMPROMISED or lab == REPLAYER: return lab
                best = lab
        return best
