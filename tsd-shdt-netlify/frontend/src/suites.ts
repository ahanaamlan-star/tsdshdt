export const SUITES: { id: string; title: string; note: string }[] = [
  { id: "ablation", title: "Ablation A0–A5 (mixed faults + collusion attack)", note: "primary comparison, paired seeds" },
  { id: "ablation_equal_detection", title: "Ablation with identical probe cadence", note: "isolates restart/retry policy from probe timing" },
  { id: "ablation_noattack", title: "Ablation, mixed faults, no attack", note: "" },
  { id: "attacks", title: "Trust vs attack scenarios (A2 vs A3)", note: "precision/recall/F1/false-quarantine vs hidden ground truth" },
  { id: "ckpt_interval", title: "Checkpoint interval sensitivity (10–120 s)", note: "RPO / overhead trade-off" },
  { id: "retention", title: "Outage longer than replay retention", note: "" },
  { id: "partition", title: "Network partition (publisher buffer depth)", note: "" },
  { id: "event_rate", title: "Event-rate sensitivity", note: "" },
  { id: "density", title: "Neighbourhood density (zone size)", note: "" },
  { id: "devices", title: "Device count 100/500 (end-to-end)", note: "5k/10k are component micro-benchmarks, see 'scaling'" },
  { id: "replay_constrained", title: "Throughput/deadline-constrained replay", note: "where trust scheduling can matter" },
  { id: "trust_weights", title: "Trust weight sensitivity", note: "" },
];
export const OTHER = [
  { id: "calibration", cmd: "python -m experiments.calibrate" }, { id: "detector", cmd: "python -m experiments.detector" },
  { id: "scaling", cmd: "python -m experiments.scaling" }, { id: "live_process", cmd: "python -m experiments.live_run --seeds 3" },
];
