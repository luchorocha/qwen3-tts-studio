import { useEffect, useMemo, useRef, useState } from "react";
import { apiGet, apiPostForm, errorMessage } from "../api";
import ReferenceAudio from "../components/ReferenceAudio";
import { EmptyState, Notice, Spinner, formatMs } from "../components/Common";
import { useStudioState } from "../context/StudioStateContext";
import type { Options, Transcription } from "../types";

function fmtClock(sec: number, millisSep: "," | "."): string {
  const t = Math.max(0, sec);
  const ms = Math.floor((t - Math.floor(t)) * 1000);
  const total = Math.floor(t);
  const h = String(Math.floor(total / 3600)).padStart(2, "0");
  const m = String(Math.floor((total % 3600) / 60)).padStart(2, "0");
  const s = String(total % 60).padStart(2, "0");
  return `${h}:${m}:${s}${millisSep}${String(ms).padStart(3, "0")}`;
}

function toSrt(r: Transcription): string {
  return r.segments
    .map((s, i) => `${i + 1}\n${fmtClock(s.start, ",")} --> ${fmtClock(s.end, ",")}\n${s.text}\n`)
    .join("\n");
}

function toVtt(r: Transcription): string {
  const cues = r.segments
    .map((s) => `${fmtClock(s.start, ".")} --> ${fmtClock(s.end, ".")}\n${s.text}`)
    .join("\n\n");
  return `WEBVTT\n\n${cues}\n`;
}

function downloadText(filename: string, text: string, type = "text/plain") {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export default function Transcribe() {
  const { pushToast } = useStudioState();
  const [options, setOptions] = useState<Options | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [recording, setRecording] = useState(false);
  const [modelId, setModelId] = useState("");
  const [language, setLanguage] = useState("auto");
  const [wordTimestamps, setWordTimestamps] = useState(true);
  const [vad, setVad] = useState(true);
  const [knownText, setKnownText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<Transcription | null>(null);
  const [now, setNow] = useState(0);
  const audioRef = useRef<HTMLAudioElement | null>(null);

  useEffect(() => {
    apiGet<Options>("/api/options")
      .then((o) => {
        setOptions(o);
        const available = (o.stt_models || []).filter((m) => m.available);
        setModelId(o.default_stt_model || available[0]?.id || "");
      })
      .catch((e) => setError(errorMessage(e)));
  }, []);

  const audioUrl = useMemo(() => {
    if (!file) return "";
    return URL.createObjectURL(file);
  }, [file]);
  useEffect(() => () => { if (audioUrl) URL.revokeObjectURL(audioUrl); }, [audioUrl]);

  const sttModels = options?.stt_models || [];
  const availableModels = sttModels.filter((m) => m.available);
  const noModel = options !== null && availableModels.length === 0;
  const activeModel = sttModels.find((m) => m.id === modelId);

  const seek = (t: number) => {
    const a = audioRef.current;
    if (!a) return;
    a.currentTime = t;
    void a.play().catch(() => {});
  };

  const run = async () => {
    if (!file || busy) return;
    setError("");
    setBusy(true);
    try {
      const fd = new FormData();
      fd.append("file", file);
      if (modelId) fd.append("model_id", modelId);
      fd.append("language", language === "auto" ? "" : language);
      fd.append("word_timestamps", wordTimestamps ? "true" : "false");
      fd.append("vad_filter", vad ? "true" : "false");
      if (knownText.trim()) fd.append("transcript", knownText.trim());
      const r = await apiPostForm<Transcription>("/api/transcribe", fd);
      setResult(r);
      setNow(0);
      pushToast({
        kind: "success",
        title: r.alignment_mode === "forced" ? "Forced alignment ready" : "Transcription ready",
        body: `${r.duration_sec?.toFixed(1) ?? "?"} s · ${r.language}`,
      });
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  const activeWordIdx = useMemo(() => {
    if (!result?.words) return -1;
    return result.words.findIndex((w) => now >= w.start && now < w.end);
  }, [result, now]);

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Transcribe</h1>
          <p className="sub">
            Local speech-to-text (faster-whisper) with per-word timestamps. Record or upload audio,
            optionally paste the known original transcript to <strong>forced-align</strong> your exact
            words onto the timing — then play back with word highlighting or export subtitles.
          </p>
        </div>
      </div>

      {error && <Notice kind="error">{error}</Notice>}
      {noModel && (
        <Notice kind="warn" title="No STT model installed.">
          Download one with <code>.venv/bin/python scripts/download_models.py --models faster-whisper-small</code>{" "}
          (or reinstall with <code>scripts/install.sh</code> without <code>--no-stt</code>), then reload this page.
        </Notice>
      )}

      <section className="card">
        <h2>Audio</h2>
        <ReferenceAudio
          file={file}
          onChange={(f) => { setFile(f); setResult(null); setNow(0); }}
          onActive={setRecording}
          disabled={busy}
          label="Audio to transcribe · Record up to 60 s, or upload any length (max 1 h)"
        />
        <div className="form-grid">
          <label className="field">
            <span>STT model</span>
            <select value={modelId} onChange={(e) => setModelId(e.target.value)} disabled={busy || noModel}>
              {sttModels.map((m) => (
                <option key={m.id} value={m.id} disabled={!m.available}>
                  {m.label || m.id}{m.available ? "" : " (not installed)"}
                </option>
              ))}
            </select>
            {activeModel?.description && <span className="dim small">{activeModel.description}</span>}
          </label>
          <label className="field">
            <span>Language</span>
            <select value={language} onChange={(e) => setLanguage(e.target.value)} disabled={busy}>
              <option value="auto">Auto-detect</option>
              {(options?.stt_languages || []).map((l) => (
                <option key={l.code} value={l.code}>{l.name} ({l.code})</option>
              ))}
            </select>
          </label>
          <label className="field check-field">
            <span><input type="checkbox" checked={wordTimestamps} onChange={(e) => setWordTimestamps(e.target.checked)} disabled={busy} /> Word timestamps</span>
            <span className="dim small">Per-word start/end times (karaoke highlighting, precise subtitles)</span>
          </label>
          <label className="field check-field">
            <span><input type="checkbox" checked={vad} onChange={(e) => setVad(e.target.checked)} disabled={busy} /> Trim silence (VAD)</span>
            <span className="dim small">Faster on long recordings; avoids hallucinations on pauses</span>
          </label>
        </div>

        <label className="field">
          <span>Known transcript for forced alignment (optional)</span>
          <textarea
            rows={4}
            value={knownText}
            onChange={(e) => setKnownText(e.target.value)}
            disabled={busy}
            placeholder="Paste the exact words spoken here to timestamp YOUR text instead of the ASR guess…"
          />
          <span className="dim small">
            Recognition still supplies the timing; your words are aligned onto it verbatim.
            Leave empty for free transcription.
          </span>
        </label>

        <div className="actions-row">
          <button
            type="button"
            className="btn btn-primary"
            disabled={!file || busy || recording || noModel}
            onClick={() => void run()}
          >
            {busy ? "Transcribing…" : knownText.trim() ? "Force-align & transcribe" : "Transcribe"}
          </button>
          {busy && <Spinner label="Running in the worker (queued behind any generation)…" />}
          <span className="dim small">Runs on the shared worker — a running generation finishes first, and the TTS model unloads during STT.</span>
        </div>
      </section>

      {result && (
        <section className="card">
          <h2>Result</h2>
          <div className="stt-meta">
            <span className={`badge ${result.alignment_mode === "forced" ? "badge-accent" : ""}`}>
              {result.alignment_mode === "forced" ? "Forced alignment to your transcript" : "Recognized"}
            </span>
            <span className="dim small">
              {result.language}
              {result.language_probability !== null ? ` (${Math.round(result.language_probability * 100)}%)` : ""} ·{" "}
              {result.duration_sec?.toFixed(1)} s · {result.model_id} · {formatMs(result.transcribe_ms)} transcribe
              {result.load_ms ? ` · ${formatMs(result.load_ms)} load` : ""}
            </span>
          </div>

          {file && (
            <audio
              ref={audioRef}
              className="stt-audio"
              controls
              src={audioUrl}
              onTimeUpdate={(e) => setNow(e.currentTarget.currentTime)}
              aria-label="Transcription playback"
            />
          )}

          {result.words && result.words.length > 0 ? (
            <p className="stt-words" aria-label="Transcript with word timestamps">
              {result.words.map((w, i) => (
                <span
                  key={i}
                  className={`stt-word${i === activeWordIdx ? " active" : ""}`}
                  title={`${w.start.toFixed(2)}–${w.end.toFixed(2)} s${w.probability !== null ? ` · ${Math.round(w.probability * 100)}%` : ""}`}
                  onClick={() => seek(w.start)}
                >
                  {w.word}
                </span>
              ))}
            </p>
          ) : (
            <p className="stt-plain-text">{result.text}</p>
          )}
          <p className="dim small">Tap a word to jump to it. Highlight follows playback.</p>

          <div className="stt-segments">
            {result.segments.map((s, i) => (
              <button type="button" key={i} className="stt-segment" onClick={() => seek(s.start)}>
                <span className="mono dim small">{s.start.toFixed(1)}–{s.end.toFixed(1)} s</span>
                <span>{s.text}</span>
              </button>
            ))}
          </div>

          <div className="actions-row">
            <button type="button" className="btn btn-secondary btn-sm" onClick={() => void navigator.clipboard.writeText(result.text).then(() => pushToast({ kind: "success", title: "Transcript copied" }))}>
              Copy text
            </button>
            <button type="button" className="btn btn-ghost btn-sm" onClick={() => downloadText("transcript.txt", result.text)}>
              .txt
            </button>
            <button type="button" className="btn btn-ghost btn-sm" onClick={() => downloadText("transcript.srt", toSrt(result))}>
              .srt
            </button>
            <button type="button" className="btn btn-ghost btn-sm" onClick={() => downloadText("transcript.vtt", toVtt(result))}>
              .vtt
            </button>
            <button type="button" className="btn btn-ghost btn-sm" onClick={() => downloadText("transcript.json", JSON.stringify(result, null, 2), "application/json")}>
              .json
            </button>
          </div>
        </section>
      )}

      {!result && !busy && (
        <EmptyState title="No transcription yet">
          Record or upload audio above. Add the known transcript if you already have one — forced
          alignment timestamps your exact words, which is ideal for subtitles and karaoke-style playback.
        </EmptyState>
      )}
    </div>
  );
}
