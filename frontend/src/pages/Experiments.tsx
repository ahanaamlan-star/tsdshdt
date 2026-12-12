import { useState } from "react";
import { Card, ErrorBox, NotRun, Table, useAction } from "../ui";
import { usePoll, post } from "../api";
import { SUITES, OTHER } from "../suites";

export default function ExperimentsPage() {
  const res = usePoll<any[]>("/api/results", 4000);
  const cfgs = usePoll<any[]>("/api/configs", 60000);
  const st = usePoll<any>("/api/experiments/status", 1500);
  const act = useAction();
  const [suite, setSuite] = useState("ablation"); const [seeds, setSeeds] = useState(10);
  const done = new Set((res.data ?? []).map((r) => r.dir.split("/").pop()));
  const p = st.data?.progress;
  return (
    <>
      <h2>Experiments</h2><p className="sub">Paired seeds and identical workload/failure schedules for every configuration. Nothing is shown as a result unless the runner executed it.</p>
      <div className="grid g2">
        <Card title="Run a suite (virtual-clock simulator, real library code)">
          <div className="row"><select value={suite} onChange={(e) => setSuite(e.target.value)}>{SUITES.map((s) => <option key={s.id} value={s.id}>{s.title}</option>)}</select>
            <label>seeds <input type="number" min={1} max={100} value={seeds} onChange={(e) => setSeeds(Math.max(1, Math.min(100, +e.target.value)))} style={{ width: 70 }} /></label>
            <button className="btn primary" disabled={act.busy || st.data?.running} onClick={() => act.run(() => post("/api/experiments/run", { suite, seeds }), "experiment started")}>Run</button></div>
          <p className="muted" style={{ fontSize: 12 }}>CLI equivalent: <code>python -m experiments.run --suite {suite} --seeds {seeds}</code></p>
          <ErrorBox error={act.err} />
          {st.data?.running !== undefined && st.data.suite && <div style={{ marginTop: 8 }}>{st.data.running ? "running" : `finished (rc=${st.data.returncode})`}: <b>{st.data.suite}</b> {p?.total ? `${p.done}/${p.total} runs` : ""} · {st.data.elapsed_s?.toFixed(0)} s
            {p?.total ? <div className="bar" style={{ width: "100%", marginTop: 4 }}><div style={{ width: `${(100 * p.done) / p.total}%` }} /></div> : null}</div>}
        </Card>
        <Card title="Configurations (ablation ladder)">
          <Table rows={cfgs.data ?? []} cols={[{ k: "name", h: "id" }, { k: "description", h: "what it includes" }]} />
        </Card>
      </div>
      <Card title="Suite status">
        <Table rows={[...SUITES.map((s) => ({ id: s.id, title: s.title, cmd: `python -m experiments.run --suite ${s.id} --seeds 30` })), ...OTHER.map((o) => ({ id: o.id, title: o.id, cmd: o.cmd }))]} cols={[{ k: "id", h: "suite" }, { k: "title", h: "description" },
          { k: "s", h: "status", f: (r) => (done.has(r.id) ? <span className="okmsg">finished</span> : <b style={{ color: "var(--warn)" }}>NOT RUN</b>) }, { k: "cmd", h: "command", f: (r) => <code>{r.cmd}</code> }]} />
      </Card>
      {!res.data?.length && <NotRun cmd="bash scripts/run_all_experiments.sh" what="no results directory found" />}
    </>
  );
}
