import { Card, Pill, Table, ErrorBox } from "../ui";
import { usePoll, fmt, Status } from "../api";

const STAGES = ["NORMAL", "SUSPECTED", "ISOLATING", "CHECKPOINT_SELECT", "RESTORING", "REPLAYING", "VERIFYING", "DEGRADED", "RECOVERED", "FAILED"];

export default function RecoveryPage({ status }: { status: Status | null }) {
  const tl = usePoll<any[]>("/api/recovery/timeline", 2000);
  const runs = usePoll<any[]>("/api/recovery/runs", 2500);
  const ck = usePoll<any[]>("/api/checkpoints", 3000);
  return (
    <>
      <h2>Recovery Timeline</h2><p className="sub">Explicit state machine; every transition is logged with trigger and decision.</p>
      <Card title="Current stage"><div className="stages">{STAGES.map((s) => <span key={s} className={`stage ${s === "FAILED" ? "fail" : ""} ${status?.state === s ? "on" : ""}`}>{s}</span>)}</div>
        <p className="muted" style={{ fontSize: 12.5 }}>Replay ordering policy: per-device FIFO and declared cross-device dependencies are hard constraints. Only among causally-ready streams is the next event chosen by priority = 0.5·trust + 0.35·urgency(age/deadline) + 0.15·age. Events from quarantined devices are held for review, not discarded.</p></Card>
      <div className="grid g2" style={{ marginTop: 14 }}>
        <Card title="State transitions"><Table rows={[...(tl.data ?? [])].reverse().slice(0, 40)} empty="no recovery yet" cols={[{ k: "t", h: "time", f: (r) => new Date(r.t * 1000).toLocaleTimeString() }, { k: "to", h: "transition", f: (r) => `${r.from} → ${r.to}` }, { k: "trigger", h: "trigger" }, { k: "decision", h: "decision" }]} /></Card>
        <Card title="Checkpoints (versioned, checksummed, stored outside the worker)"><Table rows={[...(ck.data ?? [])].reverse()} empty="no checkpoint yet" cols={[{ k: "version", h: "v" }, { k: "created", h: "time", f: (r) => new Date(r.created * 1000).toLocaleTimeString() }, { k: "size_bytes", h: "bytes" }, { k: "capture_ms", h: "capture ms", f: (r) => fmt(r.capture_ms, 2) }, { k: "sha256", h: "sha256" }, { k: "urgent", h: "urgent", f: (r) => (r.urgent ? "yes" : "") }]} /></Card>
      </div>
      <Card title="Recovery runs: checkpoint selection, replay accounting, verification">
        <ErrorBox error={runs.error} />
        <Table rows={[...(runs.data ?? [])].reverse()} empty="no recovery run yet" cols={[{ k: "fault", h: "fault" }, { k: "outcome", h: "outcome", f: (r) => <Pill state={r.outcome} /> }, { k: "mttr_s", h: "MTTR s", f: (r) => fmt(r.mttr_s, 2) },
          { k: "ckpt", h: "ckpt v / age s", f: (r) => `${r.ckpt_version} / ${fmt(r.ckpt_age_s, 1)}` }, { k: "fb", h: "fallbacks", f: (r) => r.fallbacks.length }, { k: "restore_ms", h: "restore ms", f: (r) => fmt(r.restore_ms, 2) },
          { k: "e", h: "eligible", f: (r) => r.replay?.eligible ?? "—" }, { k: "a", h: "applied", f: (r) => r.replay?.applied ?? "—" }, { k: "d", h: "dup-suppressed", f: (r) => r.replay?.duplicate_suppressed ?? "—" }, { k: "h", h: "held (quarantine)", f: (r) => r.replay?.held_quarantine ?? "—" },
          { k: "x", h: "expired", f: (r) => (r.replay ? r.replay.expired_retention + r.replay.expired_deadline : "—") }, { k: "g", h: "unrecoverable gaps", f: (r) => r.replay?.unrecoverable_gaps ?? "—" }, { k: "s", h: "success", f: (r) => fmt(r.replay?.success_rate, 3) }, { k: "v", h: "verify issues", f: (r) => (r.verify_issues ?? []).join(",") }]} />
      </Card>
    </>
  );
}
