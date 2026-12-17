import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { apiDelete, apiGet, apiPost, errorMessage } from "../api";
import { AudioPlayer, EmptyState, formatDate, formatMs, formatSeconds, Notice, ProgressBar, Spinner, StatusPill } from "../components/Common";
import type { Generation } from "../types";

export default function History() {
  const [items, setItems] = useState<Generation[]>([]);
  const [total, setTotal] = useState(0);
  const [kind, setKind] = useState("");
  const [status, setStatus] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [busyId, setBusyId] = useState("");

  const refresh = async () => {
    try {
      const qs = new URLSearchParams({ limit: "100" });
      if (kind) qs.set("kind", kind);
      if (status) qs.set("status", status);
      const data = await apiGet<{ items: Generation[]; total: number }>(`/api/generations?${qs.toString()}`);
      setItems(data.items);
      setTotal(data.total);
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    setLoading(true);
    refresh();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [kind, status]);

  const hasActive = items.some((g) => g.status === "queued" || g.status === "generating");
  useEffect(() => {
    if (!hasActive) return;
    const t = setInterval(refresh, 1200);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hasActive, kind, status]);

  const regenerate = async (g: Generation) => {
    setError("");
    setBusyId(g.id);
    try {
      await apiPost(`/api/generations/${g.id}/regenerate`);
      await refresh();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusyId("");
    }
  };

  const remove = async (g: Generation) => {
    if (!window.confirm("Delete this generation and its audio file?")) return;
    setError("");
    try {
      await apiDelete(`/api/generations/${g.id}`);
      await refresh();
    } catch (e) {
      setError(errorMessage(e));
    }
  };

  const totalDuration = items.filter((g) => g.status === "done").reduce((acc, g) => acc + (g.duration_sec || 0), 0);

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>History</h1>
          <p className="sub">
            Every generation is saved on disk with its parameters, timings and metrics. Regenerate any take with one
            click — old takes remain until you delete them.
          </p>
        </div>
        <div className="filter-row">
          <select value={kind} onChange={(e) => setKind(e.target.value)}>
            <option value="">All kinds</option>
            <option value="single">Single lines</option>
            <option value="line">Dialogue lines</option>
          </select>
          <select value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">All statuses</option>
            <option value="done">Done</option>
            <option value="error">Error</option>
            <option value="queued">Queued</option>
            <option value="generating">Generating</option>
          </select>
          <button className="btn btn-secondary btn-sm" onClick={refresh}>Refresh</button>
        </div>
      </div>

      {error && <Notice kind="error">{error}</Notice>}
      <div className="dim small" style={{ marginBottom: 12 }}>
        Showing {items.length} of {total} generations · {formatSeconds(totalDuration)} of audio on this page
      </div>

      {loading ? (
        <Spinner label="Loading history…" />
      ) : !items.length ? (
        <EmptyState title="No generations found">
          Generate a line in the Studio or a dialogue to see it here.
        </EmptyState>
      ) : (
        <div className="stack">
          {items.map((g) => (
            <div className="card hist-card" key={g.id}>
              <div className="hist-main">
                <div className="hist-top">
                  <StatusPill status={g.status} />
                  <span className="badge">{g.kind === "line" ? "dialogue line" : "single line"}</span>
                  <span className="badge">{g.language}</span>
                  {g.emotion && <span className="badge">emotion: {g.emotion}</span>}
                  {g.delivery && <span className="badge">delivery: {g.delivery}</span>}
                  <span className="dim small">{formatDate(g.created_at)}</span>
                </div>
                <div className="hist-text">“{g.text}”</div>
                <div className="dim small">
                  {g.model_label} · {g.preset_speaker ? `preset ${g.preset_speaker}` : g.voice_name || "cloned voice"}
                  {g.project_id && (
                    <>
                      {" · "}
                      <Link className="link" to={`/dialogues/${g.project_id}`}>open dialogue</Link>
                    </>
                  )}
                </div>
                {g.effective_instruction && (
                  <div className="instruction-box"><span className="dim">Instruction:</span> {g.effective_instruction}</div>
                )}
                {(g.status === "queued" || g.status === "generating") && <ProgressBar progress={g.progress} stage={g.stage} />}
                {g.status === "error" && <Notice kind="error" title="Failed:">{g.error || "Unknown error"}</Notice>}
                {g.status === "done" && (
                  <>
                    <AudioPlayer src={g.audio_url || ""} />
                    <div className="metrics-line dim small">
                      <span>dur {formatSeconds(g.duration_sec)}</span>
                      <span>total {formatMs(g.total_ms)}</span>
                      <span>talker {formatMs(g.talker_ms)}</span>
                      <span>decode {formatMs(g.decode_ms)}</span>
                      <span>RTF {g.rtf ?? "—"}×</span>
                      <span>tokens {g.tokens ?? "—"}</span>
                      {g.peak_rss_mb ? <span>peak RSS {g.peak_rss_mb} MB</span> : null}
                      {g.seed !== null && g.seed !== undefined ? <span>seed {g.seed}</span> : null}
                    </div>
                  </>
                )}
                <details className="advanced">
                  <summary>Parameters & IDs</summary>
                  <pre className="pre">{JSON.stringify(g.params, null, 2)}</pre>
                  <div className="dim small mono">id {g.id}{g.reference_id ? ` · reference ${g.reference_id}` : ""}</div>
                </details>
              </div>
              <div className="btn-col">
                <button
                  className="btn btn-secondary btn-sm"
                  disabled={busyId === g.id || g.status === "queued" || g.status === "generating"}
                  onClick={() => regenerate(g)}
                >
                  {busyId === g.id ? "Queueing…" : "Regenerate"}
                </button>
                <button
                  className="btn btn-danger btn-sm"
                  disabled={g.status === "queued" || g.status === "generating"}
                  onClick={() => remove(g)}
                >
                  Delete
                </button>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
