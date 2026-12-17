import { STAGE_LABELS, STATUS_LABELS } from "../types";

export function formatSeconds(sec?: number | null): string {
  if (sec === null || sec === undefined || Number.isNaN(sec)) return "—";
  if (sec < 60) return `${sec.toFixed(2)} s`;
  const m = Math.floor(sec / 60);
  const s = sec - m * 60;
  return `${m}m ${s.toFixed(1)}s`;
}

export function formatMs(ms?: number | null): string {
  if (ms === null || ms === undefined) return "—";
  if (ms < 1000) return `${Math.round(ms)} ms`;
  return `${(ms / 1000).toFixed(2)} s`;
}

export function formatDate(iso?: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString();
}

export function ProgressBar({ progress, stage, compact }: { progress: number; stage?: string; compact?: boolean }) {
  const pct = Math.max(0, Math.min(100, Math.round(progress * 100)));
  return (
    <div className={`progress-wrap ${compact ? "compact" : ""}`}>
      <div className="progress-track">
        <div className="progress-fill" style={{ width: `${pct}%` }} />
      </div>
      <div className="progress-meta">
        <span>{STAGE_LABELS[stage || ""] || stage || "Working"}</span>
        <span>{pct}%</span>
      </div>
    </div>
  );
}

export function StatusPill({ status }: { status: string }) {
  return <span className={`pill pill-${status}`}>{STATUS_LABELS[status] || status}</span>;
}

export function Notice({
  kind = "info",
  title,
  children,
}: {
  kind?: "info" | "warn" | "error" | "success";
  title?: string;
  children: React.ReactNode;
}) {
  return (
    <div className={`notice notice-${kind}`}>
      {title && <strong>{title} </strong>}
      {children}
    </div>
  );
}

export function AudioPlayer({ src, title }: { src: string; title?: string }) {
  if (!src) return null;
  return (
    <div className="audio-row">
      <audio key={src} controls preload="none" src={src} />
      <a className="btn btn-ghost btn-sm" href={`${src}${src.includes("?") ? "&" : "?"}download=1`}>
        Download WAV
      </a>
    </div>
  );
}

export function EmptyState({ title, children }: { title: string; children?: React.ReactNode }) {
  return (
    <div className="empty">
      <div className="empty-title">{title}</div>
      {children && <div className="empty-body">{children}</div>}
    </div>
  );
}

export function Spinner({ label }: { label?: string }) {
  return (
    <span className="spinner-row">
      <span className="spinner" /> {label}
    </span>
  );
}
