"""Append an 'Implementation and Executed Validation' section (numbers read from RESULTS/) to a copy of the manuscript draft."""
import csv, json, sys, os
from docx import Document
R = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "RESULTS")
src, dst = sys.argv[1], sys.argv[2]
agg = list(csv.DictReader(open(f"{R}/ablation/aggregate.csv"))); cell = agg[0]["cell"]
g = lambda c, m: next(a for a in agg if a["cell"] == cell and a["config"] == c and a["metric"] == m)
fmt = lambda a, d=2: f"{float(a['mean']):.{d}f} [{float(a['ci95_lo']):.{d}f}, {float(a['ci95_hi']):.{d}f}]"
d = Document(src)
d.add_page_break()
d.add_heading("Implementation and Executed Validation (added; all values generated from the released prototype)", 1)
d.add_paragraph("A runnable software prototype accompanies this revision (MQTT ingress with a durable SQLite event log, trust engine, checksummed checkpoints, a ten-state recovery orchestrator, causality-preserving replay, a separate worker process and a container-healing interface). The experiments below were executed with it. Time costs of liveness probes, restart, restore and replay are modelled on a virtual clock; checkpoint and trust-update times and all event-processing logic are measured. This is a software testbed, not a physical IoT deployment.")
d.add_paragraph("Baseline disclosure: configuration A0 is a restart-only baseline with Kubernetes-style liveness probing (10 s × 3). It is not a reimplementation of SF-DTM, and results must not be labelled as SF-DTM comparisons. A0–A3 use the slow probes; A4–A5 use 2 s × 2 probes, so MTTR differences between A3 and A4 are largely probe-cadence effects; a control suite with identical probes is provided in the repository.")
cfgs = ["A0", "A1", "A2", "A3", "A4", "A5"]
rows = [("MTTD (s)", "mttd_s"), ("MTTR (s)", "mttr_s"), ("Availability", "availability", 3), ("Benign events missing from final state", "benign_loss_rate", 3), ("Poisoned events applied (fraction)", "contamination_rate", 3), ("Replay success (settled)", "replay_success_rate", 3)]
d.add_paragraph(f"Table V-A. Ablation under mixed faults with a collusion attack ({cell}); 30 paired seeds, mean [95% t-interval].")
t = d.add_table(rows=1, cols=7); t.style = "Table Grid"
for i, h in enumerate(["Metric"] + cfgs): t.rows[0].cells[i].text = h
for r in rows:
    c = t.add_row().cells; c[0].text = r[0]
    for i, cf in enumerate(cfgs):
        try: c[i + 1].text = fmt(g(cf, r[1]), r[2] if len(r) > 2 else 2)
        except Exception: c[i + 1].text = "n/a"
d.add_paragraph("Observed: replay (A2) removes loss of persisted events but, without trust admission, applies essentially all poisoned events; trust-aware admission (A3) reduces this. Trust recall is limited for on-off, replay and subtle-poisoning attacks (see PAPER_TABLES.md, Table P4). Trust thresholds 0.7/0.4 are demonstrator defaults; a held-out calibration is reported in Table P13.")
d.add_paragraph("Not run: LSTM detector comparison, SF-DTM or CRIU baselines, Docker Compose end-to-end execution, device counts above a few hundred end-to-end (component micro-benchmarks only), physical IoT testbed. Availability should be recomputed from these runs rather than from the earlier Table 3 values; Eq. 13 (A = MTBF/(MTBF+MTTR)) was verified on all 180 ablation runs and holds to within 1e-4 only when MTTR is measured from the onset of the outage; MTTR measured from fault injection (as reported in Table V-A) additionally includes detection time and must not be substituted into Eq. 13. Full tables, definitions and statistical tests: PAPER_TABLES.md.")
d.save(dst)
