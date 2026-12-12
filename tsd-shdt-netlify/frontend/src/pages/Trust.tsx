import { useState } from "react";
import { Card, Stat, Table, Bar, ErrorBox, useAction } from "../ui";
import { usePoll, post, fmt, Status } from "../api";

const MODES = [["none", "none (all benign)"], ["single", "single compromised device"], ["collusion", "colluding recommenders + biased data"], ["badmouth", "bad-mouthing recommenders"], ["onoff", "on-off attack"], ["highcompromised", "compromised high-trust device"], ["replay", "replay / stale sequence numbers"], ["poison", "data poisoning (subtle: set intensity ~2.5)"]];

export default function TrustPage({ status }: { status: Status | null }) {
  const dev = usePoll<any[]>("/api/devices", 2500);
  const th = usePoll<any>("/api/trust/thresholds", 30000);
  const q = usePoll<any>("/api/quarantine", 2500);
  const al = usePoll<any[]>("/api/alerts", 2500);
  const ev = usePoll<any>("/api/evaluator", 3000);
  const act = useAction();
  const [mode, setMode] = useState("collusion"); const [frac, setFrac] = useState(0.2); const [inten, setInten] = useState(6);
  const rows = [...(dev.data ?? [])].sort((a, b) => (a.score ?? 9) - (b.score ?? 9));
  return (
    <>
      <h2>Trust &amp; Security</h2><p className="sub">Direct, indirect and contextual trust per device; quarantine holds (never discards) events and keeps a manual release path.</p>
      {th.data && <div className="banner"><b>Thresholds:</b> high {th.data.theta_high} / low {th.data.theta_low} — {th.data.label}. Weights ω = [{th.data.omega.join(", ")}], aggregation = {th.data.aggregation}.</div>}
      <div className="grid g2">
        <Card title="Attack scenario (simulator)">
          <div className="row"><select value={mode} onChange={(e) => setMode(e.target.value)}>{MODES.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></div>
          <div className="row" style={{ marginTop: 8 }}><label>attacker fraction <input type="number" step={0.05} min={0} max={0.4} value={frac} onChange={(e) => setFrac(+e.target.value)} style={{ width: 70 }} /></label>
            <label>bias intensity (σ) <input type="number" step={0.5} min={0.5} max={12} value={inten} onChange={(e) => setInten(+e.target.value)} style={{ width: 70 }} /></label></div>
          <div className="row" style={{ marginTop: 8 }}><button className="btn primary" disabled={act.busy} onClick={() => act.run(() => post("/api/attacks", { mode, fraction: frac, intensity: inten }), "scenario applied from now on")}>Apply scenario</button></div>
          {act.msg && <div className="okmsg">{act.msg}</div>}<ErrorBox error={act.err} />
          <p className="muted" style={{ fontSize: 12 }}>Ground-truth labels live only in the simulator and the evaluator; the trust engine sees observable evidence only.</p>
        </Card>
        <Card title="Evaluator vs hidden ground truth">
          {ev.data?.available ? <div className="grid g4"><Stat label="precision" value={fmt(ev.data.precision, 2)} /><Stat label="recall" value={fmt(ev.data.recall, 2)} /><Stat label="F1" value={fmt(ev.data.f1, 2)} />
            <Stat label="TP / FP / TN / FN" value={`${ev.data.TP}/${ev.data.FP}/${ev.data.TN}/${ev.data.FN}`} hint={ev.data.unit} /></div> : <div className="muted">{ev.data?.note ?? "evaluator inactive"}</div>}
        </Card>
      </div>
      <div className="grid g2" style={{ marginTop: 14 }}>
        <Card title={`Quarantine (${q.data?.held.length ?? 0} devices held)`}>
          <Table rows={(q.data?.held ?? []).map((d: string) => ({ d }))} empty="no device quarantined" cols={[{ k: "d", h: "device" }, { k: "a", h: "manual review", f: (r) => <button className="btn" disabled={act.busy} onClick={() => act.run(() => post(`/api/quarantine/${r.d}/release`), `${r.d} released`)}>Release</button> }]} />
        </Card>
        <Card title="Alerts"><Table rows={[...(al.data ?? [])].reverse().slice(0, 12)} empty="no alerts" cols={[{ k: "t", h: "time", f: (r) => new Date(r.t * 1000).toLocaleTimeString() }, { k: "kind", h: "kind" }, { k: "device", h: "device", f: (r) => r.device ?? "" }, { k: "reasons", h: "reasons / note", f: (r) => (r.reasons ?? [r.note ?? ""]).join(", ") }]} /></Card>
      </div>
      <Card title={`Devices (${rows.length}) — trust components`} right={status ? <span className="muted">{status.counts.trust_updates ?? 0} trust updates</span> : null}>
        <Table rows={rows} cols={[{ k: "device", h: "device" }, { k: "zone", h: "zone" }, { k: "td", h: "direct", f: (r) => <Bar v={r.td} /> }, { k: "tid", h: "indirect", f: (r) => (r.tid == null ? <span className="muted">n/a</span> : <Bar v={r.tid} />) }, { k: "tc", h: "contextual", f: (r) => <Bar v={r.tc} /> },
          { k: "score", h: "decision", f: (r) => <><Bar v={r.score} color={r.score < 0.4 ? "var(--bad)" : r.score < 0.7 ? "var(--warn)" : "var(--ok)"} /> {fmt(r.score, 2)}</> }, { k: "quarantined", h: "held", f: (r) => (r.quarantined ? "YES" : "") }, { k: "reasons", h: "reason codes", f: (r) => (r.reasons ?? []).join(", ") }]} />
      </Card>
    </>
  );
}
