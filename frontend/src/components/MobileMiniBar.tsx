// Persistent mini-bar: shows the active generation (progress/stage) or acts
// as a mini audio player. Fixed above `.mobile-nav` on mobile, floating
// bottom-right pill on desktop. Mounted once in Layout so state survives
// every tab switch.
import { useNavigate } from "react-router-dom";
import { useStudioState } from "../context/StudioStateContext";
import { STAGE_LABELS } from "../types";

function fmtTime(sec: number): string {
  if (!Number.isFinite(sec) || sec < 0) return "0:00";
  const m = Math.floor(sec / 60);
  const s = Math.floor(sec % 60);
  return `${m}:${s.toString().padStart(2, "0")}`;
}

export default function MobileMiniBar() {
  const {
    activeGeneration,
    health,
    audio,
    playing,
    currentTime,
    duration,
    togglePlay,
    seekAudio,
    closeAudio,
  } = useStudioState();
  const navigate = useNavigate();

  const gen = activeGeneration;
  const busy = gen && (gen.status === "queued" || gen.status === "generating");
  const queued = health?.queued_count ?? 0;

  if (!busy && !audio) return null;

  // ---------------------------------------------------- active generation
  if (busy) {
    const pct = Math.max(0, Math.min(100, Math.round((gen!.progress || 0) * 100)));
    const stage = STAGE_LABELS[gen!.stage || ""] || gen!.stage || "Working";
    const snippet = (gen!.text || "").replace(/\s+/g, " ").trim();
    const target = gen!.project_id ? `/dialogues/${gen!.project_id}` : "/";
    return (
      <div
        className="mobile-minibar minibar-job"
        role="button"
        tabIndex={0}
        onClick={() => navigate(target)}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === " ") navigate(target);
        }}
      >
        <span className="minibar-pulse" aria-hidden="true" />
        <div className="minibar-main">
          <div className="minibar-line">
            <span className="minibar-stage">
              {gen!.status === "queued" ? "Queued" : `${stage}`}
              {gen!.status === "generating" && ` · ${pct}%`}
            </span>
            {queued > 0 && <span className="minibar-queued">+{queued} queued</span>}
          </div>
          <div className="minibar-track">
            <div
              className={`minibar-fill${gen!.status === "queued" ? " queued" : ""}`}
              style={{ width: `${gen!.status === "queued" ? 4 : pct}%` }}
            />
          </div>
          {snippet && <div className="minibar-snippet">{snippet}</div>}
        </div>
        <span className="minibar-go" aria-hidden="true">
          ›
        </span>
      </div>
    );
  }

  // ------------------------------------------------------------- player
  const pct = duration > 0 ? (currentTime / duration) * 100 : 0;
  return (
    <div className="mobile-minibar minibar-player" onClick={(e) => e.stopPropagation()}>
      <button
        type="button"
        className="minibar-play"
        aria-label={playing ? "Pause" : "Play"}
        onClick={togglePlay}
      >
        {playing ? "❚❚" : "▶"}
      </button>
      <div
        className="minibar-main"
        role="button"
        tabIndex={0}
        onClick={() => audio?.linkTo && navigate(audio.linkTo)}
        onKeyDown={(e) => {
          if ((e.key === "Enter" || e.key === " ") && audio?.linkTo) navigate(audio.linkTo);
        }}
      >
        <div className="minibar-line">
          <span className="minibar-stage">{audio?.title || "Audio"}</span>
          <span className="minibar-time">
            {fmtTime(currentTime)} / {fmtTime(duration)}
          </span>
        </div>
        <input
          className="minibar-scrub"
          type="range"
          min={0}
          max={duration || 0}
          step={0.05}
          value={currentTime}
          aria-label="Seek"
          onClick={(e) => e.stopPropagation()}
          onChange={(e) => seekAudio(Number(e.target.value))}
          style={{ ["--scrub-pct" as string]: `${pct}%` }}
        />
      </div>
      <button
        type="button"
        className="minibar-close"
        aria-label="Close player"
        onClick={closeAudio}
      >
        ✕
      </button>
    </div>
  );
}
