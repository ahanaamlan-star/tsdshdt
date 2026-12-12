import { useCallback, useEffect, useRef, useState } from "react";

// Static (Netlify) mode: built with VITE_STATIC=1, result files are fetched from /results/... instead of the backend.
export const API_BASE: string = ((import.meta as any).env?.VITE_API_BASE ?? "").replace(/\/$/, "");
export const getKey = () => { try { return localStorage.getItem("tsd_api_key") ?? ""; } catch { return ""; } };
export const setKey = (k: string) => { try { localStorage.setItem("tsd_api_key", k); } catch { /* ignore */ } };
const STATIC = (import.meta as any).env?.VITE_STATIC === "1";
function mapStatic(path: string): string {
  if (!STATIC) return path;
  if (path.startsWith("/api/results/file?path=")) return "/results/" + decodeURIComponent(path.split("path=")[1]);
  if (path.startsWith("/api/results")) return "/results-index.json";
  return path;
}

export async function api<T = any>(path: string, init?: RequestInit): Promise<T> {
  const key = getKey();
  const r = await fetch(API_BASE + mapStatic(path), { ...init, headers: { "Content-Type": "application/json", ...(key ? { "X-API-Key": key } : {}), ...(init?.headers ?? {}) } });
  if (!r.ok) {
    let detail = r.statusText;
    try { const j = await r.json(); detail = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail); } catch { /* ignore */ }
    throw new Error(`${r.status}: ${detail}`);
  }
  const ct = r.headers.get("content-type") ?? "";
  return (ct.includes("json") ? r.json() : r.text()) as Promise<T>;
}

export const post = <T = any>(path: string, body?: unknown) => api<T>(path, { method: "POST", body: JSON.stringify(body ?? {}) });

/** Poll a GET endpoint. Errors are surfaced, never swallowed. */
export function usePoll<T = any>(path: string, ms = 2000): { data: T | null; error: string | null; reload: () => void } {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const alive = useRef(true);
  const load = useCallback(() => {
    api<T>(path).then((d) => { if (alive.current) { setData(d); setError(null); } }).catch((e) => { if (alive.current) setError(String(e.message ?? e)); });
  }, [path]);
  useEffect(() => { alive.current = true; load(); const t = setInterval(load, ms); return () => { alive.current = false; clearInterval(t); }; }, [load, ms]);
  return { data, error, reload: load };
}

export type Status = {
  config: string; config_desc: string; features: Record<string, boolean>; state: string; routing: boolean; ready: boolean; worker_alive: boolean; runtime: string;
  recovering: boolean; partitioned: boolean; events_per_s: number; persisted: number; applied_in_worker: number | null; backlog: number | null; availability_measured: number;
  uptime_s: number; degrade_level: number; quarantined: string[]; checkpoints: number; counts: Record<string, number>; recoveries: number; last_trust_update_ms: number | null; thresholds_note: string;
};

/** Live status via Server-Sent Events with an accumulating history for charts. */
export function useStatusStream(): { status: Status | null; history: { t: number; eps: number; backlog: number; avail: number }[]; error: string | null } {
  const [status, setStatus] = useState<Status | null>(null);
  const [history, setHistory] = useState<{ t: number; eps: number; backlog: number; avail: number }[]>([]);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let es: EventSource | null = null;
    let poll: ReturnType<typeof setInterval> | null = null;
    const accept = (s: any) => {
      if (s.error) { setError(String(s.error)); return; }
      setError(null); setStatus(s);
      setHistory((h) => [...h.slice(-119), { t: Date.now() / 1000, eps: s.events_per_s, backlog: s.backlog ?? 0, avail: (s.availability_measured ?? 1) * 100 }]);
    };
    const tick = () => api("/api/status").then(accept).catch((e) => setError(String(e.message)));
    const startPoll = () => { tick(); poll = setInterval(tick, 1500); };
    if (typeof EventSource !== "undefined") {
      es = new EventSource(API_BASE + "/api/stream");
      es.onmessage = (m) => { try { accept(JSON.parse(m.data)); } catch { /* ignore malformed */ } };
      es.onerror = () => { setError("live stream disconnected (retrying)"); };
    } else startPoll();
    return () => { es?.close(); if (poll) clearInterval(poll); };
  }, []);
  return { status, history, error };
}

export function parseCsv(text: string): Record<string, string>[] {
  const lines = text.trim().split(/\r?\n/);
  if (lines.length < 2) return [];
  const head = lines[0].split(",");
  return lines.slice(1).map((l) => { const c = l.split(","); return Object.fromEntries(head.map((h, i) => [h, c[i]])); });
}

export const fmt = (v: unknown, d = 3): string => {
  const n = typeof v === "string" ? parseFloat(v) : (v as number);
  if (v === null || v === undefined || v === "" || Number.isNaN(n)) return "—";
  if (!Number.isFinite(n)) return n > 0 ? "∞" : "−∞";
  return Math.abs(n) >= 1000 ? n.toFixed(0) : n.toFixed(d);
};
