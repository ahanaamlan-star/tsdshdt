import { useEffect, useState } from "react";
import { BarChart, Bar as RBar, XAxis, YAxis, Tooltip, ResponsiveContainer, CartesianGrid, ErrorBar, Legend, LineChart, Line } from "recharts";
import { Card, NotRun, Table, ErrorBox } from "../ui";
import { api, parseCsv, fmt, usePoll } from "../api";

type Agg = { cell: string; config: string; metric: string; n: string; mean: string; sd: string; median: string; ci95_lo: string; ci95_hi: string };
const num = (x: string) => parseFloat(x);

function useCsv(path: string) {
  const [rows, setRows] = useState<any[] | null>(null); const [err, setErr] = useState<string | null>(null);
  useEffect(() => { let on = true; api<string>(`/api/results/file?path=${encodeURIComponent(path)}`).then((t) => on && setRows(parseCsv(t))).catch((e) => on && (setRows(null), setErr(String(e.message)))); return () => { on = false; }; }, [path]);
  return { rows, err };
}
function useJson(path: string) {
  const [d, setD] = useState<any | null>(null);
  useEffect(() => { let on = true; api<string>(`/api/results/file?path=${encodeURIComponent(path)}`).then((t) => on && setD(JSON.parse(t))).catch(() => on && setD(null)); return () => { on = false; }; }, [path]);
  return d;
}

function MetricChart({ agg, metric, title, unit, cell }: { agg: Agg[]; metric: string; title: string; unit: string; cell: string }) {
  const data = agg.filter((a) => a.metric === metric && a.cell === cell).map((a) => ({ config: a.config, mean: num(a.mean), err: [num(a.mean) - num(a.ci95_lo), num(a.ci95_hi) - num(a.mean)] }));
  if (!data.length || data.every((d) => Number.isNaN(d.mean))) return null;
  return <Card title={title}><ResponsiveContainer width="100%" height={200}><BarChart data={data}><CartesianGrid strokeDasharray="3 3" opacity={0.3} /><XAxis dataKey="config" /><YAxis label={{ value: unit, angle: -90, position: "insideLeft" }} /><Tooltip formatter={(v: number) => v.toFixed(4)} />
    <RBar dataKey="mean" fill="#2f6fd0"><ErrorBar dataKey="err" width={4} stroke="#555" /></RBar></BarChart></ResponsiveContainer><div className="muted" style={{ fontSize: 11 }}>mean with 95% t-interval over paired seeds</div></Card>;
}

function Ablation({ suite, title }: { suite: string; title: string }) {
  const a = useCsv(`${suite}/aggregate.csv`); const t = useCsv(`${suite}/paired_tests.csv`); const sum = useJson(`${suite}/summary.json`);
  if (!a.rows) return <Card title={title}><NotRun cmd={`python -m experiments.run --suite ${suite} --seeds 30`} /></Card>;
  const agg = a.rows as Agg[]; const cell = agg[0].cell;
  const mets = ["mttd_s", "mttr_s", "availability", "benign_loss_rate", "contamination_rate", "zone_mean_mae", "replay_success_rate", "trust_f1", "false_quarantine_rate"];
  const cfgs = [...new Set(agg.map((x) => x.config))];
  return (
    <Card title={title}>
      {sum && <div className="muted" style={{ fontSize: 12 }}>{sum.runs} runs · {sum.seeds} seeds · {sum.time_model}</div>}
      <div className="grid g2" style={{ marginTop: 8 }}>
        <MetricChart agg={agg} cell={cell} metric="mttr_s" title="MTTR (injection → verified recovery)" unit="seconds" />
        <MetricChart agg={agg} cell={cell} metric="availability" title="Measured availability" unit="fraction" />
        <MetricChart agg={agg} cell={cell} metric="benign_loss_rate" title="Benign events missing from final DT state" unit="fraction" />
        <MetricChart agg={agg} cell={cell} metric="contamination_rate" title="Poisoned events applied to DT state" unit="fraction" />
      </div>
      <Table rows={mets.map((m) => ({ m, ...Object.fromEntries(cfgs.map((c) => { const r = agg.find((x) => x.config === c && x.metric === m && x.cell === cell); return [c, r ? `${fmt(r.mean, 3)} [${fmt(r.ci95_lo, 3)}, ${fmt(r.ci95_hi, 3)}]` : "—"]; })) }))}
        cols={[{ k: "m", h: "metric (mean [95% CI])" }, ...cfgs.map((c) => ({ k: c, h: c }))]} />
      <h4>Paired significance (Holm-corrected)</h4>
      <Table rows={(t.rows ?? []).filter((r) => r.metric === "mttr_s" || r.metric === "benign_loss_rate" || r.metric === "contamination_rate")} cols={[{ k: "comparison", h: "comparison" }, { k: "kind", h: "vs" }, { k: "metric", h: "metric" }, { k: "mean_diff", h: "mean diff", f: (r) => fmt(r.mean_diff, 4) }, { k: "test", h: "test" }, { k: "p", h: "p", f: (r) => fmt(r.p, 4) }, { k: "p_holm", h: "p (Holm)", f: (r) => fmt(r.p_holm, 4) }, { k: "dz", h: "Cohen dz", f: (r) => fmt(r.dz, 2) }]} />
    </Card>
  );
}

function Sweep({ suite, title, metrics }: { suite: string; title: string; metrics: [string, string][] }) {
  const a = useCsv(`${suite}/aggregate.csv`);
  if (!a.rows) return <Card title={title}><NotRun cmd={`python -m experiments.run --suite ${suite} --seeds 30`} /></Card>;
  const agg = a.rows as Agg[]; const cells = [...new Set(agg.map((x) => x.cell))]; const cfgs = [...new Set(agg.map((x) => x.config))];
  return <Card title={title}><Table rows={cells.flatMap((c) => cfgs.map((g) => ({ cell: c, config: g, ...Object.fromEntries(metrics.map(([m]) => { const r = agg.find((x) => x.cell === c && x.config === g && x.metric === m); return [m, r && r.n !== "0" ? `${fmt(r.mean, 3)} ±${fmt((num(r.ci95_hi) - num(r.ci95_lo)) / 2, 3)}` : "—"]; })) })))}
    cols={[{ k: "cell", h: "setting" }, { k: "config", h: "cfg" }, ...metrics.map(([m, h]) => ({ k: m, h }))]} /><div className="muted" style={{ fontSize: 11 }}>mean ± half-width of 95% t-interval</div></Card>;
}

export default function ResultsPage() {
  const attacks = useCsv("attacks/aggregate.csv"); const det = useJson("detector/aggregate.json"); const sc = useJson("scaling/scaling.json"); const cal = useJson("calibration/calibration.json"); const live = useJson("live_process/aggregate.json");
  const all = usePoll<any[]>("/api/results", 10000);
  return (
    <>
      <h2>Results</h2><p className="sub">Only values produced by executed experiments are shown; anything else is marked NOT RUN. Time costs in the simulator are modelled (see summary notes); checkpoint capture, trust-update latency and the live-process runs are measured.</p>
      <ErrorBox error={all.error} />
      <Ablation suite="ablation" title="Ablation A0–A5 — mixed faults + collusion attack" />
      <Ablation suite="ablation_equal_detection" title="Ablation with identical (fast) probes for all configurations" />
      <Card title="Trust vs hidden ground truth, by attack (config A3, unit = device × 5 s window)">
        {attacks.rows ? (() => { const cells = [...new Set((attacks.rows as Agg[]).map((x) => x.cell))]; const g = (c: string, m: string) => { const r = (attacks.rows as Agg[]).find((x) => x.cell === c && x.config === "A3" && x.metric === m); return r ? num(r.mean) : NaN; };
          return <><ResponsiveContainer width="100%" height={260}><BarChart data={cells.map((c) => ({ c, precision: g(c, "trust_precision"), recall: g(c, "trust_recall"), f1: g(c, "trust_f1"), fq: g(c, "false_quarantine_rate") }))}><CartesianGrid strokeDasharray="3 3" opacity={0.3} /><XAxis dataKey="c" interval={0} fontSize={11} /><YAxis domain={[0, 1]} label={{ value: "fraction", angle: -90, position: "insideLeft" }} /><Tooltip /><Legend /><RBar dataKey="precision" fill="#2f6fd0" /><RBar dataKey="recall" fill="#1f9d63" /><RBar dataKey="f1" fill="#d98a00" /><RBar dataKey="fq" name="false-quarantine rate" fill="#d64545" /></BarChart></ResponsiveContainer>
            <Table rows={cells.map((c) => ({ c, A2: fmt(g(c, "contamination_rate")), A3: fmt((attacks.rows as Agg[]).find((x) => x.cell === c && x.config === "A3" && x.metric === "contamination_rate")?.mean), delay: fmt((attacks.rows as Agg[]).find((x) => x.cell === c && x.config === "A3" && x.metric === "trust_detection_delay_s")?.mean, 1) }))} cols={[{ k: "c", h: "attack" }, { k: "A3", h: "contamination (A3)" }, { k: "delay", h: "mean detection delay s" }]} /></>; })() : <NotRun cmd="python -m experiments.run --suite attacks --seeds 30" />}
      </Card>
      <Sweep suite="ckpt_interval" title="Checkpoint interval τchk (RPO / overhead)" metrics={[["benign_loss_rate", "benign loss"], ["ckpt_age_at_failure_s", "ckpt age at failure s"], ["ckpt_overhead_ratio", "capture time ÷ interval"], ["ckpt_storage_MB_per_hr", "storage MB/hr"], ["ckpt_size_mean_B", "ckpt bytes"]]} />
      <Sweep suite="retention" title="Outage longer than replay retention" metrics={[["replay_expired_retention", "expired (retention)"], ["benign_loss_rate", "benign loss"], ["mttr_s", "MTTR s"]]} />
      <Sweep suite="partition" title="Network partition vs publisher buffer depth" metrics={[["partition_overflow_lost", "overflow lost"], ["never_persisted_benign", "never persisted"], ["benign_loss_rate", "benign loss"], ["replay_success_rate", "replay success"]]} />
      <Sweep suite="replay_constrained" title="Throughput/deadline-constrained replay" metrics={[["replay_success_rate", "replay success"], ["replay_unrecoverable_gaps", "gaps"], ["contamination_rate", "contamination"], ["benign_loss_rate", "benign loss"]]} />
      <Sweep suite="event_rate" title="Event-rate sensitivity" metrics={[["mttr_s", "MTTR s"], ["benign_loss_rate", "benign loss"], ["trust_update_ms_mean", "trust update ms"]]} />
      <Sweep suite="density" title="Neighbourhood density" metrics={[["trust_precision", "precision"], ["trust_recall", "recall"], ["trust_f1", "F1"], ["false_quarantine_rate", "false-quarantine"]]} />
      <Sweep suite="devices" title="Device count (end-to-end, 100 and 500)" metrics={[["mttr_s", "MTTR s"], ["trust_update_ms_mean", "trust update ms"], ["ckpt_size_mean_B", "ckpt bytes"], ["ckpt_capture_ms_mean", "capture ms"]]} />
      <Sweep suite="trust_weights" title="Trust weight sensitivity (ω = direct, indirect, contextual)" metrics={[["trust_precision", "precision"], ["trust_recall", "recall"], ["trust_f1", "F1"], ["false_quarantine_rate", "false-quarantine"]]} />
      <Card title="Threshold calibration (separate calibration seeds) and test evaluation">
        {cal ? <><div className="muted" style={{ fontSize: 12 }}>{cal.selection_rule}; calibration seeds {cal.calibration_seeds}, test seeds {cal.test_seeds}. Chosen θ_low = <b>{cal.chosen_theta_low}</b> (demonstrator default {cal.default_theta_low}).</div>
          <Table rows={cal.calibration_table} cols={[{ k: "theta_low", h: "θ_low" }, { k: "mean_f1", h: "mean F1", f: (r) => fmt(r.mean_f1, 3) }, { k: "mean_recall", h: "recall", f: (r) => fmt(r.mean_recall, 3) }, { k: "mean_precision", h: "precision", f: (r) => fmt(r.mean_precision, 3) }, { k: "mean_false_quarantine", h: "false-quarantine", f: (r) => fmt(r.mean_false_quarantine, 3) }]} /></> : <NotRun cmd="python -m experiments.calibrate" />}
      </Card>
      <Card title="Anomaly detectors on identical labelled windows">
        {det ? <><Table rows={["threshold", "isolation_forest"].map((d) => ({ d, ...Object.fromEntries(["precision", "recall", "f1", "fpr", "detection_delay_s", "cpu_ms_per_sample"].map((m) => [m, fmt(det[d][m].mean, 3)])) }))} cols={["d", "precision", "recall", "f1", "fpr", "detection_delay_s", "cpu_ms_per_sample"].map((k) => ({ k, h: k }))} />
          <div className="notrun" style={{ marginTop: 8 }}><b>LSTM: {det.lstm.status}</b> — {det.lstm.reason}</div><div className="muted" style={{ fontSize: 12 }}>Energy: {det.resources.threshold.method}</div></> : <NotRun cmd="python -m experiments.detector" />}
      </Card>
      <Card title="Component scaling micro-benchmarks (measured on this host)">
        {sc ? <Table rows={sc.rows} cols={[{ k: "devices", h: "devices" }, { k: "trust_update_ms", h: "trust update ms", f: (r) => fmt(r.trust_update_ms, 1) }, { k: "checkpoint_bytes", h: "ckpt bytes" }, { k: "checkpoint_capture_ms", h: "capture ms", f: (r) => fmt(r.checkpoint_capture_ms, 1) }, { k: "checkpoint_restore_ms", h: "restore ms", f: (r) => fmt(r.checkpoint_restore_ms, 1) }, { k: "ingress_memory_eps", h: "ingress ev/s (memory log)", f: (r) => fmt(r.ingress_memory_eps, 0) }]} /> : <NotRun cmd="python -m experiments.scaling" />}
      </Card>
      <Card title="Live-process experiment (real worker OS process, SIGKILL, wall-clock)">
        {live ? <Table rows={Object.keys(live).map((k) => ({ k, mttd: fmt(live[k].mttd_s.mean, 2), mttr: fmt(live[k].mttr_s.mean, 2), av: fmt(live[k].availability.mean, 4), miss: fmt(live[k].missing_rate.mean, 4), n: live[k].mttr_s.n }))} cols={[{ k: "k", h: "config" }, { k: "n", h: "n runs" }, { k: "mttd", h: "MTTD s" }, { k: "mttr", h: "MTTR s" }, { k: "av", h: "availability" }, { k: "miss", h: "events missing from worker" }]} /> : <NotRun cmd="python -m experiments.live_run --seeds 3" />}
      </Card>
    </>
  );
}
