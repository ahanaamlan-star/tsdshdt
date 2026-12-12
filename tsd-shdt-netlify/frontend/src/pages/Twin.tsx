import { LineChart, Line, XAxis, YAxis, Tooltip, ResponsiveContainer, BarChart, Bar as RBar, CartesianGrid, Legend } from "recharts";
import { Card, ErrorBox, Table, Stat } from "../ui";
import { usePoll, fmt } from "../api";

export default function TwinPage() {
  const st = usePoll<any>("/api/dt/state", 2000);
  const tel = usePoll<any[]>("/api/telemetry", 2000);
  const ev = usePoll<any[]>("/api/events/recent?limit=40", 2000);
  const zones = Object.entries(st.data?.zone_means ?? {}).map(([z, v]) => ({ zone: z, mean: v as number }));
  return (
    <>
      <h2>Digital Twin</h2><p className="sub">Virtual asset model maintained by the DT worker (separate process/container) from ordered telemetry.</p>
      <ErrorBox error={st.error} />
      <div className="grid g4">
        <Stat label="events applied (exactly once)" value={st.data?.n_applied ?? "—"} /><Stat label="devices tracked" value={st.data?.devices ?? "—"} />
        <Stat label="held (gap / dependency)" value={st.data?.pending ?? "—"} /><Stat label="duplicates suppressed" value={st.data?.dup_suppressed ?? "—"} />
        <Stat label="unrecoverable seqs skipped" value={st.data?.skipped_gaps ?? "—"} /><Stat label="state hash" value={<code>{st.data?.hash ?? "—"}</code>} />
      </div>
      <div className="grid g2" style={{ marginTop: 14 }}>
        <Card title="Virtual asset: mean sensor value per zone">
          <ResponsiveContainer width="100%" height={230}><BarChart data={zones}><CartesianGrid strokeDasharray="3 3" opacity={0.3} /><XAxis dataKey="zone" /><YAxis label={{ value: "sensor units", angle: -90, position: "insideLeft" }} /><Tooltip formatter={(v: number) => v.toFixed(3)} /><RBar dataKey="mean" fill="#2f6fd0" /></BarChart></ResponsiveContainer>
        </Card>
        <Card title="Worker runtime telemetry (cpu / mem fraction, health Hc)">
          <ResponsiveContainer width="100%" height={230}><LineChart data={(tel.data ?? []).filter((x) => x.up)}><CartesianGrid strokeDasharray="3 3" opacity={0.3} /><XAxis dataKey="t" tickFormatter={(t) => new Date(t * 1000).toLocaleTimeString()} minTickGap={60} /><YAxis domain={[0, 1]} label={{ value: "fraction (0–1)", angle: -90, position: "insideLeft" }} /><Tooltip labelFormatter={(t) => new Date((t as number) * 1000).toLocaleTimeString()} /><Legend />
            <Line dataKey="cpu" stroke="#d64545" dot={false} isAnimationActive={false} /><Line dataKey="mem" stroke="#d98a00" dot={false} isAnimationActive={false} /><Line dataKey="health" name="Hc" stroke="#1f9d63" dot={false} isAnimationActive={false} /></LineChart></ResponsiveContainer>
        </Card>
      </div>
      <Card title="Most recent telemetry events at the durable ingress">
        <Table rows={[...(ev.data ?? [])].reverse()} cols={[{ k: "id", h: "event_id" }, { k: "dev", h: "device" }, { k: "seq", h: "seq" }, { k: "v", h: "value", f: (r) => fmt(r.v, 2) }, { k: "status", h: "ingest status" }, { k: "reasons", h: "observable flags", f: (r) => (r.reasons ?? []).join(", ") }]} />
      </Card>
    </>
  );
}
