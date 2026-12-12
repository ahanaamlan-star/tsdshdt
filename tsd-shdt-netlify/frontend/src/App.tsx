import { useState } from "react";
import { useStatusStream, API_BASE, getKey, setKey } from "./api";
import { Pill, ErrorBox } from "./ui";
import Overview from "./pages/Overview";
import TwinPage from "./pages/Twin";
import TrustPage from "./pages/Trust";
import RecoveryPage from "./pages/Recovery";
import ExperimentsPage from "./pages/Experiments";
import ResultsPage from "./pages/Results";
import LogsPage from "./pages/Logs";

const ICONS: Record<string, string> = { "Live Overview":"◎","Digital Twin":"◈","Trust & Security":"⛨","Recovery Timeline":"↻","Experiments":"⚗","Results":"▦","Logs & Export":"☰" };
const STATIC = (import.meta as any).env?.VITE_STATIC === "1";
const TABS = ["Live Overview", "Digital Twin", "Trust & Security", "Recovery Timeline", "Experiments", "Results", "Logs & Export"] as const;

export default function App() {
  const [tab, setTab] = useState<(typeof TABS)[number]>(STATIC ? "Results" : "Live Overview");
  const { status, history, error } = useStatusStream();
  return (
    <div className="layout">
      <nav>
        <div className="brand"><div className="logo">TS</div><div><b>TSD-SHDT</b><small>Self-healing digital twin</small></div></div>
        {TABS.map((t) => <button key={t} className={tab === t ? "on" : ""} onClick={() => setTab(t)}><span className="ic">{ICONS[t]}</span>{t}</button>)}
        <div className="navfoot">{API_BASE && <div style={{ marginBottom: 8 }}><input type="password" placeholder="API key (if required)" defaultValue={getKey()} onBlur={(e) => setKey(e.target.value)} style={{ width: "100%", fontSize: 12 }} /></div>}{status ? <><Pill state={status.state} /><div className="muted" style={{ marginTop: 6 }}>config {status.config} · {status.runtime}</div></> : <span>{STATIC ? "static demo — no live backend" : "connecting…"}</span>}</div>
      </nav>
      <main>
        {STATIC ? <div className="banner">Static demo: showing pre-computed experiment results. Live tabs need the backend (see README, Netlify section).</div> : <ErrorBox error={error} />}
        {tab === "Live Overview" && <Overview status={status} history={history} />}
        {tab === "Digital Twin" && <TwinPage />}
        {tab === "Trust & Security" && <TrustPage status={status} />}
        {tab === "Recovery Timeline" && <RecoveryPage status={status} />}
        {tab === "Experiments" && <ExperimentsPage />}
        {tab === "Results" && <ResultsPage />}
        {tab === "Logs & Export" && <LogsPage />}
      </main>
    </div>
  );
}
