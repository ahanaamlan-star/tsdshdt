import { useState } from "react";
import { LineChart, Line, XAxis, YAxis, Tooltip, ResponsiveContainer, BarChart, Bar as RBar, CartesianGrid, Legend } from "recharts";
import { Card, Stat, Pill, ErrorBox, useAction, Table } from "../ui";
import { usePoll, post, fmt, Status } from "../api";

export default function Overview({ status, history }: { status: Status | null; history: any[] }) {
  const cfgs = usePoll<any[]>("/api/configs", 60000);
  const devices = usePoll<any[]>("/api/devices", 3000);
  const runs = usePoll<any[]>("/api/recovery/runs", 3000);
  const act = useAction();
  const [seconds, setSeconds] = useState(10);
  if (!status) return <p className="muted">Waiting for backend…</p>;
  const hist = Array.from({ length: 10 }, (_, i) => ({ bin: `${(i / 10).toFixed(1)}–${((i + 1) / 10).toFixed(1)}`, n: 0 }));
  (devices.data ?? []).forEach((d) => { if (d.score != null) hist[Math.min(9, Math.floor(d.score * 10))].n++; });
  const inj = (kind: string) => act.run(() => post("/api/scenarios", { kind, seconds }), `${kind} injected`);
  return (
    <>
      <h2>Live Overview</h2><p className="sub">IoT telemetry → MQTT → durable ingress log → DT worker → trust → checkpoint → recovery. Everything below is read from the running system.</p>
      <div className="grid g4">
        <Stat label="service state" value={<Pill state={status.state} />} hint={status.recovering ? "recovery in progress" : status.ready ? "ready, routing on" : "not ready"} />
        <Stat label="events / s (ingest)" value={fmt(status.events_per_s, 1)} />
        <Stat label="durably persisted" value={status.persisted} />
        <Stat label="applied in worker" value={status.applied_in_worker ?? "—"} tone={status.worker_alive ? "ok" : "bad"} hint={status.worker_alive ? "worker alive" : "worker DOWN"} />
        <Stat label="event backlog" value={status.backlog ?? "—"} tone={(status.backlog ?? 0) > 100 ? "warn" : "ok"} />
        <Stat label="measured availability" value={`${(status.availability_measured * 100).toFixed(2)}%`} hint="1 − downtime/uptime (measured)" />
        <Stat label="checkpoints held" value={status.checkpoints} />
        <Stat label="degradation level" value={status.degrade_level} tone={status.degrade_level ? "warn" : "ok"} hint="0 normal · 1–3 shed non-critical analytics" />
      </div>
      <div className="grid g2" style={{ marginTop: 14 }}>
        <Card title="Ingest throughput & backlog">
          <ResponsiveContainer width="100%" height={220}><LineChart data={history}><CartesianGrid strokeDasharray="3 3" opacity={0.3} /><XAxis dataKey="t" tickFormatter={(t) => new Date(t * 1000).toLocaleTimeString()} minTickGap={50} /><YAxis yAxisId="a" label={{ value: "events/s", angle: -90, position: "insideLeft" }} /><YAxis yAxisId="b" orientation="right" label={{ value: "backlog (events)", angle: 90, position: "insideRight" }} /><Tooltip labelFormatter={(t) => new Date((t as number) * 1000).toLocaleTimeString()} /><Legend />
            <Line yAxisId="a" dataKey="eps" name="events/s" stroke="#2f6fd0" dot={false} isAnimationActive={false} /><Line yAxisId="b" dataKey="backlog" name="backlog" stroke="#d98a00" dot={false} isAnimationActive={false} /></LineChart></ResponsiveContainer>
        </Card>
        <Card title="Trust score distribution (decision score, all devices)">
          <ResponsiveContainer width="100%" height={220}><BarChart data={hist}><CartesianGrid strokeDasharray="3 3" opacity={0.3} /><XAxis dataKey="bin" interval={0} fontSize={10} /><YAxis allowDecimals={false} label={{ value: "devices", angle: -90, position: "insideLeft" }} /><Tooltip /><RBar dataKey="n" fill="#2f6fd0" /></BarChart></ResponsiveContainer>
          <div className="muted" style={{ fontSize: 12 }}>{status.thresholds_note}</div>
        </Card>
        <Card title="Configuration under test">
          <div className="row"><select value={status.config} onChange={(e) => act.run(() => post("/api/config", { name: e.target.value }), "configuration switched")}>{(cfgs.data ?? []).map((c) => <option key={c.name} value={c.name}>{c.name}</option>)}</select></div>
          <p className="muted" style={{ fontSize: 12.5 }}>{status.config_desc}</p>
          <div className="row">{Object.entries(status.features).map(([k, v]) => <span key={k} className={`pill ${v ? "ok" : "warn"}`} style={{ opacity: v ? 1 : 0.5 }}>{k}</span>)}</div>
        </Card>
        <Card title="Failure injection (allow-listed, bounded, reversible)">
          <div className="row"><label>duration <input type="number" min={1} max={20} value={seconds} onChange={(e) => setSeconds(Math.max(1, Math.min(20, +e.target.value)))} style={{ width: 70 }} /> s</label></div>
          <div className="row" style={{ marginTop: 8 }}>
            <button className="btn danger" disabled={act.busy} onClick={() => inj("kill_worker")}>Kill DT worker</button>
            <button className="btn" disabled={act.busy} onClick={() => inj("restart_worker")}>Restart worker (plain)</button>
            <button className="btn" disabled={act.busy} onClick={() => inj("cpu_overload")}>CPU overload</button>
            <button className="btn" disabled={act.busy} onClick={() => inj("memory_pressure")}>Memory pressure</button>
            <button className="btn" disabled={act.busy} onClick={() => inj("partition")}>Network partition</button>
          </div>
          <div className="row" style={{ marginTop: 8 }}>
            <button className="btn" disabled={act.busy} onClick={() => act.run(() => post("/api/checkpoint"), "checkpoint written")}>Checkpoint now</button>
            <button className="btn primary" disabled={act.busy || status.recovering} onClick={() => act.run(() => post("/api/recover"), "recovery finished")}>Run recovery now</button>
          </div>
          {act.msg && <div className="okmsg">{act.msg}</div>}<ErrorBox error={act.err} />
          <p className="muted" style={{ fontSize: 12 }}>Partition = the ingress disconnects from the broker for the chosen time; with Mosquitto persistent sessions QoS-1 messages queue and are redelivered. Only the DT worker can be controlled; no arbitrary container or command is reachable from here.</p>
        </Card>
      </div>
      <Card title="Recent recoveries">
        <Table rows={(runs.data ?? []).slice(-6).reverse()} empty="no recovery yet — inject a failure above" cols={[
          { k: "fault", h: "fault" }, { k: "outcome", h: "outcome", f: (r) => <Pill state={r.outcome} /> }, { k: "mttr_s", h: "MTTR s", f: (r) => fmt(r.mttr_s, 2) },
          { k: "ckpt_version", h: "checkpoint" }, { k: "ckpt_age_s", h: "ckpt age s", f: (r) => fmt(r.ckpt_age_s, 1) },
          { k: "replay", h: "replayed / eligible", f: (r) => (r.replay ? `${r.replay.applied} / ${r.replay.eligible}` : "—") }]} />
      </Card>
    </>
  );
}
