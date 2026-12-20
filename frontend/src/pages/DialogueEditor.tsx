import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { apiDelete, apiGet, apiPatch, apiPost, errorMessage } from "../api";
import { AudioPlayer, CollapsibleNotice, EmptyState, formatDate, formatSeconds, Notice, ProgressBar, Spinner, StatusPill, useConfirm } from "../components/Common";
import { useStudioState } from "../context/StudioStateContext";
import type { Character, Generation, Line, Options, ProjectDetail, ProjectExport, Voice } from "../types";

const PALETTE = ["#6366f1", "#ec4899", "#f59e0b", "#10b981", "#06b6d4", "#f43f5e", "#8b5cf6", "#84cc16"];

export default function DialogueEditor() {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const [project, setProject] = useState<ProjectDetail | null>(null);
  const [options, setOptions] = useState<Options | null>(null);
  const [voices, setVoices] = useState<Voice[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [lastExport, setLastExport] = useState<ProjectExport | null>(null);
  const [silence, setSilence] = useState(0.6);
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [baseModel, setBaseModel] = useState("");
  const [settingsDirty, setSettingsDirty] = useState(false);
  const [mobileTab, setMobileTab] = useState<"lines" | "cast" | "export">("lines");
  const confirm = useConfirm();
  const { trackGeneration } = useStudioState();

  const [charName, setCharName] = useState("");
  const [charMode, setCharMode] = useState<"voice" | "preset">("voice");
  const [charVoice, setCharVoice] = useState("");
  const [charPreset, setCharPreset] = useState("Vivian");
  const [editChar, setEditChar] = useState<string | null>(null);
  const [editCharForm, setEditCharForm] = useState<any>({});

  const refresh = async () => {
    if (!id) return;
    try {
      const p = await apiGet<ProjectDetail>(`/api/projects/${id}`);
      setProject(p);
      if (!settingsDirty) {
        setTitle(p.title);
        setDescription(p.description);
        setBaseModel(p.base_model_id);
        setSilence(p.silence_sec);
      }
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    setLoading(true);
    setError("");
    refresh();
    Promise.all([apiGet<Options>("/api/options"), apiGet<Voice[]>("/api/voices")])
      .then(([opts, vcs]) => {
        setOptions(opts);
        setVoices(vcs);
        if (vcs.length) setCharVoice(vcs[0].id);
      })
      .catch((e) => setError(errorMessage(e)));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);

  const hasActive = !!project?.lines.some((l) => l.status === "queued" || l.status === "generating");
  useEffect(() => {
    if (!project || !hasActive || !id) return;
    const t = setInterval(async () => {
      try {
        const p = await apiGet<ProjectDetail>(`/api/projects/${id}`);
        setProject(p);
      } catch {
        /* ignore transient */
      }
    }, 900);
    return () => clearInterval(t);
  }, [project?.id, hasActive, id]);

  // Refresh when "generating" finishes so we fetch final state once more.
  const wasActive = useRef(false);
  useEffect(() => {
    if (wasActive.current && !hasActive && project && id) {
      apiGet<ProjectDetail>(`/api/projects/${id}`).then(setProject).catch(() => {});
    }
    wasActive.current = hasActive;
  }, [hasActive, id, project]);

  const patchLineInProject = (updated: Line) => {
    setProject((p) => (p ? { ...p, lines: p.lines.map((l) => (l.id === updated.id ? updated : l)) } : p));
  };

  const charsById = useMemo(() => {
    const map: Record<string, Character> = {};
    for (const c of project?.characters || []) map[c.id] = c;
    return map;
  }, [project?.characters]);

  const doneCount = project?.lines.filter((l) => l.status === "done").length || 0;

  // ------------------------------------------------------------- characters
  const addCharacter = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!id || !project) return;
    setError("");
    if (!charName.trim()) {
      setError("Character name is required.");
      return;
    }
    const color = PALETTE[project.characters.length % PALETTE.length];
    const body: any = { name: charName, color };
    if (charMode === "voice") {
      if (!charVoice) {
        setError("Create a voice profile in the Voices tab first, or choose a preset speaker.");
        return;
      }
      body.voice_id = charVoice;
    } else {
      body.preset_speaker = charPreset;
    }
    try {
      await apiPost(`/api/projects/${id}/characters`, body);
      setCharName("");
      await refresh();
    } catch (err) {
      setError(errorMessage(err));
    }
  };

  const saveCharacter = async (charId: string, fields: any) => {
    setError("");
    try {
      await apiPatch(`/api/characters/${charId}`, fields);
      setEditChar(null);
      await refresh();
    } catch (e) {
      setError(errorMessage(e));
    }
  };

  const deleteCharacter = async (charId: string) => {
    const ok = await confirm({
      title: "Delete this character?",
      message: "Lines assigned to it will need a new character.",
      confirmLabel: "Delete",
      danger: true,
    });
    if (!ok) return;
    try {
      await apiDelete(`/api/characters/${charId}`);
      await refresh();
    } catch (e) {
      setError(errorMessage(e));
    }
  };

  // ------------------------------------------------------------------ lines
  const addLine = async () => {
    if (!id || !project) return;
    setError("");
    try {
      await apiPost(`/api/projects/${id}/lines`, {
        character_id: project.characters[0]?.id || null,
        text: "",
        language: "Spanish",
      });
      await refresh();
    } catch (e) {
      setError(errorMessage(e));
    }
  };

  const deleteLine = async (lineId: string) => {
    const ok = await confirm({
      title: "Delete this line?",
      message: "The line and its generation history link are removed.",
      confirmLabel: "Delete",
      danger: true,
    });
    if (!ok) return;
    try {
      await apiDelete(`/api/lines/${lineId}`);
      await refresh();
    } catch (e) {
      setError(errorMessage(e));
    }
  };

  const moveLine = async (index: number, dir: -1 | 1) => {
    if (!project || !id) return;
    const target = index + dir;
    if (target < 0 || target >= project.lines.length) return;
    const ids = project.lines.map((l) => l.id);
    [ids[index], ids[target]] = [ids[target], ids[index]];
    try {
      const p = await apiPost<ProjectDetail>(`/api/projects/${id}/lines/reorder`, { line_ids: ids });
      setProject(p);
    } catch (e) {
      setError(errorMessage(e));
    }
  };

  const generateLine = async (lineId: string) => {
    setError("");
    try {
      const gen = await apiPost<Generation>(`/api/lines/${lineId}/generate`);
      if (gen?.id) trackGeneration(gen);
      await refresh();
    } catch (e) {
      setError(errorMessage(e));
    }
  };

  const generateProject = async (onlyMissing: boolean) => {
    if (!id) return;
    if (!onlyMissing) {
      const ok = await confirm({
        title: "Regenerate every line?",
        message:
          "Every line that is not already queued is regenerated. Existing audio will be replaced by the new take (old takes stay in History).",
        confirmLabel: "Regenerate all",
        danger: true,
      });
      if (!ok) return;
    }
    setError("");
    setBusy("generate");
    try {
      const res = await apiPost<{ generations: Generation[]; skipped: string[] }>(`/api/projects/${id}/generate`, { only_missing: onlyMissing });
      if (!res.generations.length) {
        setError(onlyMissing ? "Nothing to generate — every line already has audio. Use “Regenerate all” to redo lines." : "No lines could be queued.");
      } else if (res.generations[0]?.id) {
        trackGeneration(res.generations[0]);
      }
      await refresh();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy("");
    }
  };

  const combine = async () => {
    if (!id || !project) return;
    setError("");
    setBusy("combine");
    try {
      const exp = await apiPost<ProjectExport>(`/api/projects/${id}/combine`, { silence_sec: silence });
      setLastExport(exp);
      await refresh();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy("");
    }
  };

  const saveSettings = async () => {
    if (!id) return;
    setError("");
    try {
      await apiPatch(`/api/projects/${id}`, {
        title,
        description,
        base_model_id: baseModel,
        silence_sec: silence,
      });
      setSettingsDirty(false);
      const p = await apiGet<ProjectDetail>(`/api/projects/${id}`);
      setProject(p);
      setTitle(p.title);
      setDescription(p.description);
      setBaseModel(p.base_model_id);
      setSilence(p.silence_sec);
    } catch (e) {
      setError(errorMessage(e));
    }
  };

  const deleteProject = async () => {
    if (!id || !project) return;
    const ok = await confirm({
      title: `Delete dialogue "${project.title}"?`,
      message: "All lines, characters and exports of this project are removed.",
      confirmLabel: "Delete",
      danger: true,
    });
    if (!ok) return;
    try {
      await apiDelete(`/api/projects/${id}`);
      navigate("/dialogues");
    } catch (e) {
      setError(errorMessage(e));
    }
  };

  if (loading) return <div className="page"><Spinner label="Loading dialogue…" /></div>;
  if (!project) {
    return (
      <div className="page">
        <Notice kind="error">{error || "Dialogue project not found."}</Notice>
        <Link className="btn btn-secondary" to="/dialogues">← Back to dialogues</Link>
      </div>
    );
  }

  const baseModels = (options?.models || []).filter((m) => m.kind === "base");
  const speakers = options?.speakers || [];

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <Link to="/dialogues" className="back-link">← All dialogues</Link>
          <h1>{project.title}</h1>
          <div className="dim small">
            {project.lines.length} lines · {doneCount} generated · {project.characters.length} characters
          </div>
        </div>
        <div className="actions-row">
          <button className="btn btn-secondary" onClick={() => generateProject(true)} disabled={busy !== "" || !project.lines.length}>
            {busy === "generate" ? "Queueing…" : "Generate all missing"}
          </button>
          <button className="btn btn-ghost" onClick={() => generateProject(false)} disabled={busy !== "" || !project.lines.length}>
            Regenerate all
          </button>
        </div>
      </div>

      {error && <Notice kind="error">{error}</Notice>}

      <CollapsibleNotice
        kind="info"
        summary="How direction works here: Base cloning picks a tagged reference variant; preset speakers get real instructions."
      >
        <strong>How direction works here:</strong> Characters backed by a <strong>cloned voice</strong> use a Base model
        — no native instruction channel; the line's emotion/delivery only picks a matching{" "}
        <em>tagged reference variant</em> (otherwise the default reference). Characters backed by a{" "}
        <strong>preset speaker</strong> use CustomVoice 1.7B with a real natural-language instruction. Mixing both in
        one project makes the single worker swap models between lines (grouped to minimize reloads).
      </CollapsibleNotice>

      <nav className="mobile-subtabs" aria-label="Editor sections">
        <button
          type="button"
          className={`mobile-subtab${mobileTab === "lines" ? " active" : ""}`}
          onClick={() => setMobileTab("lines")}
        >
          Lines <span className="subtab-count">{project.lines.length}</span>
        </button>
        <button
          type="button"
          className={`mobile-subtab${mobileTab === "cast" ? " active" : ""}`}
          onClick={() => setMobileTab("cast")}
        >
          Cast <span className="subtab-count">{project.characters.length}</span>
        </button>
        <button
          type="button"
          className={`mobile-subtab${mobileTab === "export" ? " active" : ""}`}
          onClick={() => setMobileTab("export")}
        >
          Export
        </button>
      </nav>

      <div className="editor-grid" data-tab={mobileTab}>
        <div className="stack">
          {/* Characters */}
          <section className="card editor-cast">
            <h2>Characters</h2>
            {project.characters.length === 0 && <div className="dim small">No characters yet — add at least one below.</div>}
            <div className="char-list">
              {project.characters.map((c) => (
                <div className="char-item" key={c.id} style={{ borderLeftColor: c.color }}>
                  {editChar === c.id ? (
                    <div className="char-edit">
                      <input
                        value={editCharForm.name}
                        onChange={(e) => setEditCharForm({ ...editCharForm, name: e.target.value })}
                        placeholder="Name"
                      />
                      <select
                        value={editCharForm.assignment}
                        onChange={(e) => setEditCharForm({ ...editCharForm, assignment: e.target.value })}
                      >
                        <optgroup label="Cloned voice profiles">
                          {voices.map((v) => (
                            <option key={v.id} value={`voice:${v.id}`}>{v.name} ({v.reference_count} refs)</option>
                          ))}
                          <option value="voice:">— no cloned voice —</option>
                        </optgroup>
                        <optgroup label="CustomVoice presets">
                          {speakers.map((s) => (
                            <option key={s.id} value={`preset:${s.id}`}>{s.id} — {s.description}</option>
                          ))}
                        </optgroup>
                      </select>
                      <button className="btn btn-primary btn-sm" onClick={() => {
                        const [kind, val] = (editCharForm.assignment || "").split(":");
                        const fields: any = { name: editCharForm.name };
                        if (kind === "voice") { fields.voice_id = val || null; fields.preset_speaker = ""; }
                        else { fields.preset_speaker = val; fields.voice_id = null; }
                        saveCharacter(c.id, fields);
                      }}>Save</button>
                      <button className="btn btn-ghost btn-sm" onClick={() => setEditChar(null)}>Cancel</button>
                    </div>
                  ) : (
                    <>
                      <div className="grow">
                        <div className="char-name">
                          <span className="color-dot" style={{ background: c.color }} />
                          {c.name}
                        </div>
                        <div className="dim small">
                          {c.voice_id
                            ? `Cloned voice: ${voices.find((v) => v.id === c.voice_id)?.name || "(deleted voice)"}`
                            : c.preset_speaker
                              ? `CustomVoice preset: ${c.preset_speaker} (real instructions)`
                              : "No voice assigned"}
                        </div>
                      </div>
                      <div className="ref-actions">
                        <button className="btn btn-secondary btn-sm" onClick={() => {
                          setEditChar(c.id);
                          setEditCharForm({
                            name: c.name,
                            assignment: c.voice_id ? `voice:${c.voice_id}` : c.preset_speaker ? `preset:${c.preset_speaker}` : "voice:",
                          });
                        }}>Edit</button>
                        <button className="btn btn-danger btn-sm" onClick={() => deleteCharacter(c.id)}>Delete</button>
                      </div>
                    </>
                  )}
                </div>
              ))}
            </div>

            <form className="char-add" onSubmit={addCharacter}>
              <input value={charName} onChange={(e) => setCharName(e.target.value)} placeholder="New character name" />
              <select value={charMode} onChange={(e) => setCharMode(e.target.value as any)}>
                <option value="voice">Cloned voice profile</option>
                <option value="preset">CustomVoice preset speaker</option>
              </select>
              {charMode === "voice" ? (
                <select value={charVoice} onChange={(e) => setCharVoice(e.target.value)}>
                  {!voices.length && <option value="">No voice profiles yet</option>}
                  {voices.map((v) => (
                    <option key={v.id} value={v.id}>{v.name} ({v.reference_count} refs)</option>
                  ))}
                </select>
              ) : (
                <select value={charPreset} onChange={(e) => setCharPreset(e.target.value)}>
                  {speakers.map((s) => (
                    <option key={s.id} value={s.id}>{s.id} — {s.description}</option>
                  ))}
                </select>
              )}
              <button className="btn btn-secondary" type="submit">Add character</button>
            </form>
          </section>

          {/* Lines */}
          <section className="stack editor-lines">
            {project.lines.length === 0 ? (
              <EmptyState title="No lines yet">
                Add characters, then add dialogue lines in order. Each line can override language, emotion and delivery.
              </EmptyState>
            ) : (
              project.lines.map((line, idx) => (
                <LineEditor
                  key={line.id}
                  line={line}
                  index={idx}
                  total={project.lines.length}
                  characters={project.characters}
                  options={options}
                  onUpdated={patchLineInProject}
                  onGenerate={() => generateLine(line.id)}
                  onDelete={() => deleteLine(line.id)}
                  onMove={(dir) => moveLine(idx, dir)}
                />
              ))
            )}
            <div>
              <button className="btn btn-secondary" onClick={addLine} disabled={!project.characters.length}>
                + Add line
              </button>
              {!project.characters.length && <span className="dim small"> Add a character first.</span>}
            </div>
          </section>
        </div>

        {/* Right rail */}
        <aside className="stack editor-export">
          <section className="card">
            <h2>Combine & export</h2>
            <label className="field">
              <span>Silence between lines (seconds): {silence}</span>
              <input
                type="range" min={0} max={3} step={0.05} value={Math.min(3, Math.max(0, silence))}
                onChange={(e) => { setSilence(Number(e.target.value)); setSettingsDirty(true); }}
              />
            </label>
            <div className="actions-row">
              <button className="btn btn-primary" onClick={combine} disabled={busy !== "" || !project.lines.length || doneCount !== project.lines.length}>
                {busy === "combine" ? "Combining…" : "Combine & export ZIP"}
              </button>
            </div>
            {doneCount !== project.lines.length && (
              <div className="dim small">All {project.lines.length} lines must be generated first ({doneCount}/{project.lines.length} done).</div>
            )}
            {lastExport && (
              <div className="export-result">
                <div className="success-text">Export ready · {formatSeconds(lastExport.duration_sec)} · silence {lastExport.silence_sec}s</div>
                <AudioPlayer src={lastExport.audio_url} />
                <a className="btn btn-secondary btn-sm" href={lastExport.download_url}>Download ZIP (combined WAV + individual lines + manifest)</a>
              </div>
            )}
            {project.exports.length > 0 && (
              <div className="exports-list">
                <h3>Previous exports</h3>
                {project.exports.map((exp) => (
                  <div className="export-item" key={exp.id}>
                    <div className="small">
                      {formatDate(exp.created_at)} · {formatSeconds(exp.duration_sec)} · silence {exp.silence_sec}s
                    </div>
                    <div className="ref-actions">
                      <a className="btn btn-ghost btn-sm" href={exp.audio_url} target="_blank" rel="noreferrer">WAV</a>
                      <a className="btn btn-secondary btn-sm" href={exp.download_url}>ZIP</a>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </section>

          <section className="card">
            <h2>Project settings</h2>
            <label className="field">
              <span>Title</span>
              <input value={title} onChange={(e) => { setTitle(e.target.value); setSettingsDirty(true); }} />
            </label>
            <label className="field">
              <span>Description</span>
              <textarea rows={2} value={description} onChange={(e) => { setDescription(e.target.value); setSettingsDirty(true); }} />
            </label>
            <label className="field">
              <span>Base model for cloned voices</span>
              <select value={baseModel} onChange={(e) => { setBaseModel(e.target.value); setSettingsDirty(true); }}>
                {baseModels.map((m) => (
                  <option key={m.id} value={m.id}>{m.label} {m.installed ? "" : "— not installed"}</option>
                ))}
              </select>
            </label>
            <div className="actions-row">
              <button className="btn btn-secondary btn-sm" onClick={saveSettings} disabled={!settingsDirty}>Save settings</button>
              <button className="btn btn-danger btn-sm" onClick={deleteProject}>Delete project</button>
            </div>
          </section>
        </aside>
      </div>
    </div>
  );
}

function LineEditor({
  line,
  index,
  total,
  characters,
  options,
  onUpdated,
  onGenerate,
  onDelete,
  onMove,
}: {
  line: Line;
  index: number;
  total: number;
  characters: Character[];
  options: Options | null;
  onUpdated: (line: Line) => void;
  onGenerate: () => void;
  onDelete: () => void;
  onMove: (dir: -1 | 1) => void;
}) {
  const [draft, setDraft] = useState({
    character_id: line.character_id || "",
    text: line.text,
    language: line.language,
    emotion: line.emotion,
    delivery: line.delivery,
    seed: line.params?.seed === undefined || line.params?.seed === null ? "" : String(line.params.seed),
  });
  const [saveError, setSaveError] = useState("");
  const [savedFlash, setSavedFlash] = useState(false);
  // Direction controls are collapsed behind a summary pill on mobile.
  const [controlsOpen, setControlsOpen] = useState(
    () => typeof window === "undefined" || window.innerWidth > 820
  );
  const timerRef = useRef<number | null>(null);
  const draftRef = useRef(draft);
  draftRef.current = draft;

  useEffect(() => {
    setDraft({
      character_id: line.character_id || "",
      text: line.text,
      language: line.language,
      emotion: line.emotion,
      delivery: line.delivery,
      seed: line.params?.seed === undefined || line.params?.seed === null ? "" : String(line.params.seed),
    });
    setSaveError("");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [line.id, line.updated_at]);

  useEffect(() => {
    return () => {
      if (timerRef.current) window.clearTimeout(timerRef.current);
    };
  }, []);

  const active = line.status === "queued" || line.status === "generating";

  const scheduleSave = (next: typeof draft) => {
    setDraft(next);
    setSaveError("");
    if (timerRef.current) window.clearTimeout(timerRef.current);
    timerRef.current = window.setTimeout(async () => {
      const d = draftRef.current;
      const patch: any = {};
      if ((d.character_id || null) !== (line.character_id || null)) patch.character_id = d.character_id || null;
      if (d.text !== line.text) patch.text = d.text;
      if (d.language !== line.language) patch.language = d.language;
      if (d.emotion !== line.emotion) patch.emotion = d.emotion;
      if (d.delivery !== line.delivery) patch.delivery = d.delivery;
      const oldSeed = line.params?.seed === undefined || line.params?.seed === null ? "" : String(line.params.seed);
      if (d.seed !== oldSeed) {
        const parsed = d.seed === "" ? null : Number(d.seed);
        if (d.seed !== "" && (parsed === null || !Number.isFinite(parsed) || parsed < 0 || parsed > 2147483647)) {
          setSaveError("Seed must be an integer between 0 and 2147483647");
          return;
        }
        patch.params = { ...(line.params || {}), seed: parsed };
      }
      if (!Object.keys(patch).length) return;
      try {
        const updated = await apiPatch<Line>(`/api/lines/${line.id}`, patch);
        onUpdated(updated);
        setSavedFlash(true);
        window.setTimeout(() => setSavedFlash(false), 1200);
      } catch (e) {
        setSaveError(errorMessage(e));
      }
    }, 700);
  };

  const char = characters.find((c) => c.id === (line.character_id || ""));
  const lastGen = line.current_generation;
  const isPreset = !!char?.preset_speaker;
  const hasDirection = !!(line.emotion || line.delivery);

  return (
    <div className={`card line-card ${active ? "line-active" : ""}`}>
      <div className="line-rail">
        <div className="line-num">{index + 1}</div>
        <button className="icon-btn" title="Move up" disabled={index === 0} onClick={() => onMove(-1)}>↑</button>
        <button className="icon-btn" title="Move down" disabled={index === total - 1} onClick={() => onMove(1)}>↓</button>
        <button className="icon-btn danger" title="Delete line" onClick={onDelete}>✕</button>
      </div>
      <div className="line-body">
        <div className="line-top">
          <select
            value={draft.character_id}
            onChange={(e) => scheduleSave({ ...draft, character_id: e.target.value })}
            disabled={active}
          >
            <option value="">— Unassigned —</option>
            {characters.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name} {c.preset_speaker ? `(preset: ${c.preset_speaker})` : c.voice_id ? "(cloned voice)" : "(no voice)"}
              </option>
            ))}
          </select>
          <div className="grow" />
          <StatusPill status={line.status} />
          {savedFlash && <span className="dim small">Saved</span>}
        </div>

        <textarea
          rows={2}
          value={draft.text}
          placeholder="Dialogue line…"
          maxLength={options?.max_text_chars || 800}
          onChange={(e) => scheduleSave({ ...draft, text: e.target.value })}
          disabled={active}
        />

        <button
          type="button"
          className="line-summary-btn"
          aria-expanded={controlsOpen}
          onClick={() => setControlsOpen((v) => !v)}
        >
          <span className="line-summary-pill">
            {draft.language} · {draft.emotion || "neutral"}
            {draft.delivery ? ` · ${draft.delivery}` : ""}
          </span>
          <span className="line-summary-caret" aria-hidden="true">
            {controlsOpen ? "▴" : "▾"}
          </span>
        </button>

        <div className={`line-controls${controlsOpen ? "" : " collapsed"}`}>
          <label className="mini-field">
            <span>Language</span>
            <select value={draft.language} onChange={(e) => scheduleSave({ ...draft, language: e.target.value })} disabled={active}>
              {(options?.languages || ["Spanish"]).map((l) => (
                <option key={l} value={l}>{l}</option>
              ))}
            </select>
          </label>
          <label className="mini-field">
            <span>Emotion</span>
            <select value={draft.emotion} onChange={(e) => scheduleSave({ ...draft, emotion: e.target.value })} disabled={active}>
              <option value="">None</option>
              {(options?.emotions || []).map((e) => (
                <option key={e.id} value={e.id}>{e.label}</option>
              ))}
            </select>
          </label>
          <label className="mini-field">
            <span>Delivery</span>
            <select value={draft.delivery} onChange={(e) => scheduleSave({ ...draft, delivery: e.target.value })} disabled={active}>
              <option value="">None</option>
              {(options?.deliveries || []).map((d) => (
                <option key={d.id} value={d.id}>{d.label}</option>
              ))}
            </select>
          </label>
          <label className="mini-field seed-field">
            <span>Seed</span>
            <input
              type="number" min={0} placeholder="random"
              value={draft.seed}
              onChange={(e) => scheduleSave({ ...draft, seed: e.target.value })}
              disabled={active}
            />
          </label>
          <div className="grow" />
          <button className="btn btn-primary btn-sm" onClick={onGenerate} disabled={active || !draft.text.trim() || !draft.character_id}>
            {active ? "Working…" : line.current_generation_id ? "Regenerate line" : "Generate line"}
          </button>
        </div>

        {saveError && <div className="error-text small">{saveError}</div>}

        {hasDirection && !isPreset && (
          <div className="hint-line small">
            Base cloning has no instruction channel — this direction will use a reference variant tagged with that
            emotion/delivery if one exists, otherwise the default reference.
          </div>
        )}
        {hasDirection && isPreset && (
          <div className="hint-line small success-text">
            CustomVoice instruction will be applied for preset speaker "{char?.preset_speaker}".
          </div>
        )}

        {active && <ProgressBar progress={line.progress} stage={line.stage} compact />}

        {line.status === "error" && lastGen && (
          <Notice kind="error" title="Generation failed:">{lastGen.error || "Unknown error"}</Notice>
        )}

        {line.status === "done" && line.audio_url && (
          <div className="line-result">
            <AudioPlayer src={line.audio_url} />
            <div className="dim small">
              {formatSeconds(lastGen?.duration_sec)} · {lastGen?.model_label || lastGen?.model_id} · RTF {lastGen?.rtf ?? "—"}× · total{" "}
              {lastGen?.total_ms ? `${(lastGen.total_ms / 1000).toFixed(1)} s` : "—"}
              {lastGen?.effective_instruction ? ` · instruction: ${lastGen.effective_instruction}` : ""}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
