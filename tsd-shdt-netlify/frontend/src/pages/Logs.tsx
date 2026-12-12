import { Card, Table } from "../ui";
import { usePoll, API_BASE } from "../api";

const EXPORTS = [["events.jsonl", "durable event log (JSON lines)"], ["trust", "trust snapshots (CSV)"], ["transitions", "recovery state transitions (CSV)"], ["checkpoints", "checkpoint metadata (CSV)"], ["recovery_runs", "recovery runs (CSV)"], ["scenarios", "injected scenarios (CSV)"], ["config", "active configuration (JSON)"]];

export default function LogsPage() {
  const ev = usePoll<any[]>("/api/events/recent?limit=100", 3000);
  const res = usePoll<any[]>("/api/results", 8000);
  return (
    <>
      <h2>Logs &amp; Export</h2><p className="sub">Raw data for independent analysis. Experiment CSV/JSON/PNG/SVG, config snapshots and software versions are in each RESULTS/&lt;suite&gt;/ folder.</p>
      <div className="grid g2">
        <Card title="Downloads"><ul>{EXPORTS.map(([k, d]) => <li key={k}><a href={`${API_BASE}/api/export/${k}`} download>{k}</a> <span className="muted">— {d}</span></li>)}</ul></Card>
        <Card title="Experiment result folders">
          <Table rows={res.data ?? []} empty="no experiment results yet" cols={[{ k: "dir", h: "folder", f: (r) => <a href={`${API_BASE}/api/results/file?path=${encodeURIComponent(r.dir + "/runs.csv")}`} target="_blank" rel="noreferrer">{r.dir}</a> }, { k: "runs", h: "runs" }, { k: "seeds", h: "seeds" }, { k: "command", h: "command", f: (r) => <code>{r.command}</code> }]} />
        </Card>
      </div>
      <Card title="Ingress log tail"><Table rows={[...(ev.data ?? [])].reverse()} cols={[{ k: "id", h: "event_id" }, { k: "status", h: "status" }, { k: "reasons", h: "flags", f: (r) => (r.reasons ?? []).join(", ") }, { k: "v", h: "value" }]} /></Card>
    </>
  );
}
