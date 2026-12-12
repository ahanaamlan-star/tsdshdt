import React from "react";

export const Card: React.FC<{ title?: string; right?: React.ReactNode; children: React.ReactNode; className?: string }> = ({ title, right, children, className }) => (
  <section className={`card ${className ?? ""}`}>{(title || right) && <header><h3>{title}</h3><div>{right}</div></header>}{children}</section>
);

export const Stat: React.FC<{ label: string; value: React.ReactNode; hint?: string; tone?: "ok" | "warn" | "bad" }> = ({ label, value, hint, tone }) => (
  <div className={`stat ${tone ?? ""}`}><div className="stat-v">{value}</div><div className="stat-l">{label}</div>{hint && <div className="stat-h">{hint}</div>}</div>
);

export const Pill: React.FC<{ state: string }> = ({ state }) => {
  const tone = state === "FAILED" ? "bad" : ["NORMAL", "RECOVERED"].includes(state) ? "ok" : "warn";
  return <span className={`pill ${tone}`}>{state}</span>;
};

export const ErrorBox: React.FC<{ error: string | null }> = ({ error }) => (error ? <div className="err" role="alert">{error}</div> : null);

export const Bar: React.FC<{ v: number | null | undefined; color?: string }> = ({ v, color }) => (
  <div className="bar" title={v == null ? "n/a" : v.toFixed(3)}><div style={{ width: `${Math.max(0, Math.min(1, v ?? 0)) * 100}%`, background: color ?? "var(--accent)" }} /></div>
);

export const NotRun: React.FC<{ cmd: string; what?: string }> = ({ cmd, what }) => (
  <div className="notrun"><b>NOT RUN</b>{what ? ` — ${what}` : ""}<br /><code>{cmd}</code></div>
);

export function Table({ cols, rows, empty }: { cols: { k: string; h: string; f?: (r: any) => React.ReactNode }[]; rows: any[]; empty?: string }) {
  if (!rows.length) return <div className="muted">{empty ?? "no data"}</div>;
  return (
    <div className="tablewrap"><table><thead><tr>{cols.map((c) => <th key={c.k}>{c.h}</th>)}</tr></thead>
      <tbody>{rows.map((r, i) => <tr key={i}>{cols.map((c) => <td key={c.k}>{c.f ? c.f(r) : String(r[c.k] ?? "")}</td>)}</tr>)}</tbody></table></div>
  );
}

export const useAction = () => {
  const [busy, setBusy] = React.useState(false); const [msg, setMsg] = React.useState<string | null>(null); const [err, setErr] = React.useState<string | null>(null);
  const run = async (fn: () => Promise<any>, ok?: string) => {
    setBusy(true); setErr(null); setMsg(null);
    try { const r = await fn(); setMsg(ok ?? (r ? JSON.stringify(r).slice(0, 200) : "done")); } catch (e: any) { setErr(String(e.message ?? e)); } finally { setBusy(false); }
  };
  return { busy, msg, err, run };
};
