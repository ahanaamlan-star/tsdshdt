import ast, dataclasses, inspect, os
import tsdshdt
from tsdshdt import trust, ingress, replay, recovery, twin, checkpoint, store, events, anomaly
from tsdshdt.events import Event

CONTROL_PLANE = ["trust", "ingress", "replay", "recovery", "twin", "checkpoint", "store", "events", "anomaly", "config"]
FORBIDDEN = ("groundtruth", "evaluator", "workload", "simulator")


def imports_of(path):
    tree = ast.parse(open(path).read()); out = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Import): out += [a.name for a in n.names]
        elif isinstance(n, ast.ImportFrom): out.append((n.module or "") + "." + ",".join(a.name for a in n.names))
    return out


def test_control_plane_never_imports_ground_truth_or_simulator():
    base = os.path.dirname(tsdshdt.__file__)
    for m in CONTROL_PLANE:
        for imp in imports_of(os.path.join(base, m + ".py")):
            assert not any(f in imp for f in FORBIDDEN), f"{m}.py imports {imp}"


def test_live_control_plane_modules_do_not_import_evaluator():
    base = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app")
    for m in ("pipeline.py", "mqtt_ingress.py", "runtime.py", "worker.py"):
        for imp in imports_of(os.path.join(base, m)): assert "evaluator" not in imp and "groundtruth" not in imp, (m, imp)


def test_events_carry_no_label_fields():
    names = {f.name for f in dataclasses.fields(Event)}
    assert not names & {"label", "is_attack", "ground_truth", "malicious", "gt"}


def test_trust_engine_api_accepts_only_observables():
    sig = inspect.signature(trust.TrustEngine.update)
    assert list(sig.parameters) == ["self", "t", "all_obs"]
    fields = {f.name for f in dataclasses.fields(trust.WindowObs)}
    assert not any("label" in f or "truth" in f or "attack" in f for f in fields)
