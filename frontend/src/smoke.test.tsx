import { render, screen, waitFor } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import App from "./App";
import { parseCsv, fmt } from "./api";

const STATUS = { config: "A5", config_desc: "Full", features: { ckpt: true, replay: true, trust: true, micro: true, degrade: true, detect: true }, state: "NORMAL", routing: true, ready: true, worker_alive: true, runtime: "process",
  recovering: false, partitioned: false, events_per_s: 40, persisted: 123, applied_in_worker: 120, backlog: 3, availability_measured: 1, uptime_s: 10, degrade_level: 0, quarantined: [], checkpoints: 2, counts: {}, recoveries: 0, last_trust_update_ms: 1, thresholds_note: "demonstrator defaults" };

beforeEach(() => {
  (globalThis as any).fetch = vi.fn(async (url: string) => {
    const body = url.includes("/api/status") ? STATUS : url.includes("/api/configs") ? [{ name: "A5", description: "Full", features: {} }] : [];
    return { ok: true, status: 200, statusText: "OK", headers: { get: () => "application/json" }, json: async () => body, text: async () => JSON.stringify(body) } as any;
  });
  (globalThis as any).EventSource = undefined;
});

describe("dashboard smoke", () => {
  it("renders the shell, all seven tabs and live state", async () => {
    render(<App />);
    for (const t of ["Live Overview", "Digital Twin", "Trust & Security", "Recovery Timeline", "Experiments", "Results", "Logs & Export"]) expect(screen.getAllByText(t).length).toBeGreaterThan(0);
    await waitFor(() => expect(screen.getAllByText("NORMAL").length).toBeGreaterThan(0));
  });
  it("csv + number helpers handle NaN and infinity honestly", () => {
    expect(parseCsv("a,b\n1,2\n3,4")).toEqual([{ a: "1", b: "2" }, { a: "3", b: "4" }]);
    expect(fmt("nan")).toBe("—"); expect(fmt(Infinity)).toBe("∞"); expect(fmt(0.12345, 2)).toBe("0.12");
  });
});
