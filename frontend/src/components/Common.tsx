import { useEffect, useState } from "react";
import { STAGE_LABELS, STATUS_LABELS } from "../types";
import { useStudioState, type ConfirmRequest } from "../context/StudioStateContext";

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

function fmtClock(sec: number): string {
  if (!Number.isFinite(sec) || sec < 0) return "0:00";
  const m = Math.floor(sec / 60);
  const s = Math.floor(sec % 60);
  return `${m}:${s.toString().padStart(2, "0")}`;
}

/**
 * Touch-friendly player backed by the shared master `<audio>` element in
 * StudioStateContext, so playback keeps going across tab switches and only
 * one clip can ever play at a time.
 */
export function AudioPlayer({ src, title, linkTo }: { src: string; title?: string; linkTo?: string }) {
  const { audio, playing, currentTime, duration, playAudio, loadAudio, seekAudio, togglePlay } =
    useStudioState();
  if (!src) return null;

  const active = audio?.src === src;
  const item = { src, title, linkTo };
  const pct = active && duration > 0 ? (currentTime / duration) * 100 : 0;

  return (
    <div className={`audio-player${active && playing ? " playing" : ""}`}>
      <button
        type="button"
        className="ap-play"
        aria-label={active && playing ? `Pause ${title || "audio"}` : `Play ${title || "audio"}`}
        onClick={() => (active ? togglePlay() : playAudio(item))}
      >
        {active && playing ? "❚❚" : "▶"}
      </button>
      <div className="ap-main">
        {title && <div className="ap-title">{title}</div>}
        <input
          className="ap-scrub"
          type="range"
          min={0}
          max={active && duration > 0 ? duration : 0}
          step={0.05}
          value={active ? currentTime : 0}
          disabled={!active || duration <= 0}
          aria-label="Seek"
          onChange={(e) => seekAudio(Number(e.target.value))}
          style={{ ["--scrub-pct" as string]: `${pct}%` }}
        />
        <div className="ap-time mono">
          {active && duration > 0
            ? `${fmtClock(currentTime)} / ${fmtClock(duration)}`
            : "Tap play"}
        </div>
      </div>
      {!active && (
        <button type="button" className="btn btn-ghost btn-sm ap-load" onClick={() => loadAudio(item)}>
          Load
        </button>
      )}
      <a
        className="btn btn-ghost btn-sm ap-dl"
        href={`${src}${src.includes("?") ? "&" : "?"}download=1`}
        download
      >
        WAV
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

/**
 * Promise-based replacement for `window.confirm`. Usage:
 *   const confirm = useConfirm();
 *   if (await confirm({ title: "Delete?", message: "…" })) …
 */
export function useConfirm() {
  return useStudioState().confirm;
}

/**
 * Long explanation that stays expanded on desktop but collapses to a one-line
 * summary with a Details toggle on mobile (warnings stay open by default).
 */
export function CollapsibleNotice({
  kind,
  summary,
  children,
}: {
  kind: "info" | "warn" | "error" | "success";
  summary: string;
  children: React.ReactNode;
}) {
  const [open, setOpen] = useState(
    () => (typeof window !== "undefined" && window.innerWidth > 820) || kind === "warn"
  );
  if (open) {
    return (
      <div className={`notice notice-${kind}`}>
        {children}
        <button type="button" className="notice-toggle" onClick={() => setOpen(false)}>
          Hide details
        </button>
      </div>
    );
  }
  return (
    <div className={`notice notice-${kind} notice-compact`}>
      <span className="notice-summary">{summary}</span>
      <button type="button" className="notice-toggle" onClick={() => setOpen(true)}>
        Details
      </button>
    </div>
  );
}

/** Global confirmation sheet — mounted once by Layout. */
export function ConfirmDialog() {
  const { confirmRequest, answerConfirm } = useStudioState();
  if (!confirmRequest) return null;
  return <ConfirmDialogView request={confirmRequest} onAnswer={answerConfirm} />;
}

function ConfirmDialogView({
  request,
  onAnswer,
}: {
  request: ConfirmRequest;
  onAnswer: (accepted: boolean) => void;
}) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onAnswer(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onAnswer]);

  const danger = request.danger !== false;
  return (
    <div
      className="modal-backdrop"
      onClick={(e) => {
        if (e.target === e.currentTarget) onAnswer(false);
      }}
    >
      <div
        className="confirm-sheet"
        role="dialog"
        aria-modal="true"
        aria-label={request.title}
      >
        <div className="confirm-title">{request.title}</div>
        <div className="confirm-message">{request.message}</div>
        <div className="confirm-actions">
          <button type="button" className="btn btn-ghost" onClick={() => onAnswer(false)}>
            {request.cancelLabel || "Cancel"}
          </button>
          <button
            type="button"
            className={`btn ${danger ? "btn-danger" : "btn-primary"}`}
            autoFocus
            onClick={() => onAnswer(true)}
          >
            {request.confirmLabel || "Confirm"}
          </button>
        </div>
      </div>
    </div>
  );
}
