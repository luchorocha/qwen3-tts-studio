import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { apiDelete, apiGet, apiPost, errorMessage } from "../api";
import { EmptyState, formatDate, Notice, Spinner, useConfirm } from "../components/Common";
import type { Options, ProjectDetail, ProjectSummary } from "../types";

export default function Dialogues() {
  const [projects, setProjects] = useState<ProjectSummary[]>([]);
  const [options, setOptions] = useState<Options | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [showCreate, setShowCreate] = useState(false);
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [baseModel, setBaseModel] = useState("");
  const [silence, setSilence] = useState(0.6);
  const [busy, setBusy] = useState(false);
  const navigate = useNavigate();
  const confirm = useConfirm();

  const refresh = async () => {
    try {
      setProjects(await apiGet<ProjectSummary[]>("/api/projects"));
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    refresh();
    apiGet<Options>("/api/options")
      .then((opts) => {
        setOptions(opts);
        setBaseModel(opts.default_base_model);
      })
      .catch(() => {});
  }, []);

  const create = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    if (!title.trim()) {
      setError("Give the project a title.");
      return;
    }
    setBusy(true);
    try {
      const p = await apiPost<ProjectDetail>("/api/projects", {
        title,
        description,
        base_model_id: baseModel || options?.default_base_model,
        silence_sec: silence,
      });
      navigate(`/dialogues/${p.id}`);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  const remove = async (p: ProjectSummary) => {
    const ok = await confirm({
      title: `Delete "${p.title}"?`,
      message:
        "Its lines and exports are removed (individual generation history is kept).",
      confirmLabel: "Delete",
      danger: true,
    });
    if (!ok) return;
    try {
      await apiDelete(`/api/projects/${p.id}`);
      await refresh();
    } catch (e) {
      setError(errorMessage(e));
    }
  };

  const baseModels = (options?.models || []).filter((m) => m.kind === "base");

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Dialogues</h1>
          <p className="sub">
            Multi-character scenes: assign a voice or expressive preset to each character, write ordered lines, generate
            them one by one, then combine with configurable silence and export a ZIP.
          </p>
        </div>
        <button className="btn btn-primary" onClick={() => setShowCreate((v) => !v)}>
          {showCreate ? "Close" : "+ New dialogue"}
        </button>
      </div>

      {error && <Notice kind="error">{error}</Notice>}

      {showCreate && (
        <form className="card" onSubmit={create}>
          <h2>New dialogue project</h2>
          <div className="form-grid">
            <label className="field">
              <span>Title *</span>
              <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="e.g. La llamada a medianoche" required />
            </label>
            <label className="field">
              <span>Base model for cloned voices</span>
              <select value={baseModel} onChange={(e) => setBaseModel(e.target.value)}>
                {baseModels.map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.label} {m.installed ? "" : "— not installed"}
                  </option>
                ))}
              </select>
            </label>
            <label className="field span-2">
              <span>Description</span>
              <input value={description} onChange={(e) => setDescription(e.target.value)} placeholder="Optional notes about the scene…" />
            </label>
            <label className="field">
              <span>Default silence between lines (seconds)</span>
              <input type="number" min={0} max={10} step={0.1} value={silence} onChange={(e) => setSilence(Number(e.target.value))} />
            </label>
          </div>
          <div className="actions-row">
            <button className="btn btn-primary" type="submit" disabled={busy}>{busy ? "Creating…" : "Create & open editor"}</button>
            <span className="dim small">Base models have no instruction channel; use a CustomVoice preset character for genuine emotion/delivery instructions.</span>
          </div>
        </form>
      )}

      {loading ? (
        <Spinner label="Loading dialogues…" />
      ) : !projects.length ? (
        <EmptyState title="No dialogue projects yet">
          Create one to assemble a scene with multiple characters, generate each line, and combine everything into a
          single WAV plus a ZIP with every individual line.
        </EmptyState>
      ) : (
        <div className="project-grid">
          {projects.map((p) => (
            <div className="card project-card" key={p.id}>
              <div className="card-head-row">
                <h2>
                  <Link to={`/dialogues/${p.id}`} className="title-link">{p.title}</Link>
                </h2>
                <button className="btn btn-danger btn-sm" onClick={() => remove(p)}>Delete</button>
              </div>
              {p.description && <p className="voice-desc">{p.description}</p>}
              <div className="project-stats">
                <span className="badge">{p.character_count} characters</span>
                <span className="badge">{p.line_count} lines</span>
                <span className="badge badge-ok">{p.done_count} generated</span>
                <span className="badge">silence {p.silence_sec}s</span>
              </div>
              <div className="dim small">Updated {formatDate(p.updated_at)}</div>
              <div className="actions-row">
                <Link className="btn btn-primary btn-sm" to={`/dialogues/${p.id}`}>Open editor →</Link>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
