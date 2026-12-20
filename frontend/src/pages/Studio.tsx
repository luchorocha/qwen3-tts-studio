import { useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { apiGet, apiPost, errorMessage } from "../api";
import { AudioPlayer, CollapsibleNotice, EmptyState, formatMs, formatSeconds, Notice, ProgressBar, Spinner } from "../components/Common";
import { useStudioState } from "../context/StudioStateContext";
import type { Generation, Options, Voice, VoiceReference } from "../types";

function matchReference(refs: VoiceReference[], emotion: string, delivery: string): { ref: VoiceReference | null; matched: boolean } {
  if (!refs.length) return { ref: null, matched: false };
  const emo = emotion.trim().toLowerCase();
  const del = delivery.trim().toLowerCase();
  let best: VoiceReference | null = null;
  let bestScore = -1;
  let bestMatched = false;
  for (const ref of refs) {
    let score = 0;
    let matched = false;
    if (emo && (ref.emotion_tag || "").trim().toLowerCase() === emo) {
      score += 4;
      matched = true;
    }
    if (del && (ref.delivery_tag || "").trim().toLowerCase() === del) {
      score += 4;
      matched = true;
    }
    if (ref.is_default) score += 1;
    if (score > bestScore) {
      best = ref;
      bestScore = score;
      bestMatched = matched;
    }
  }
  return { ref: best, matched: bestMatched };
}

function describeRef(ref: VoiceReference): string {
  const bits = [`${ref.duration_sec.toFixed(1)} s`];
  if (ref.emotion_tag) bits.push(`emotion: ${ref.emotion_tag}`);
  if (ref.delivery_tag) bits.push(`delivery: ${ref.delivery_tag}`);
  if (ref.is_default) bits.push("default");
  if (ref.x_vector_only) bits.push("x-vector only");
  return bits.join(" · ");
}

export default function Studio() {
  const [options, setOptions] = useState<Options | null>(null);
  const [voices, setVoices] = useState<Voice[]>([]);
  const [loadError, setLoadError] = useState("");
  const [mode, setMode] = useState<"clone" | "preset">("clone");
  const [voiceId, setVoiceId] = useState("");
  const [referenceId, setReferenceId] = useState("");
  const [speaker, setSpeaker] = useState("");
  const [modelId, setModelId] = useState("");
  const [text, setText] = useState("");
  const [language, setLanguage] = useState("Spanish");
  const [emotion, setEmotion] = useState("");
  const [delivery, setDelivery] = useState("");
  const [seed, setSeed] = useState("");
  const [params, setParams] = useState<Record<string, any>>({});
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [formError, setFormError] = useState("");
  const [activeJob, setActiveJob] = useState<Generation | null>(null);
  const [recent, setRecent] = useState<Generation[]>([]);
  const activeIdRef = useRef<string | null>(null);
  const { trackGeneration } = useStudioState();

  const loadRecent = async () => {
    try {
      const data = await apiGet<{ items: Generation[] }>("/api/generations?kind=single&limit=6");
      setRecent(data.items);
    } catch {
      /* non-critical */
    }
  };

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const [opts, vcs] = await Promise.all([apiGet<Options>("/api/options"), apiGet<Voice[]>("/api/voices")]);
        if (cancelled) return;
        setOptions(opts);
        setVoices(vcs);
        setParams({ ...opts.default_params });
        setModelId(opts.default_base_model);
        if (vcs.length) setVoiceId(vcs[0].id);
        if (opts.speakers.length) setSpeaker(opts.speakers[0].id);
      } catch (e) {
        if (!cancelled) setLoadError(errorMessage(e));
      }
      loadRecent();
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  // Poll the active job while it is queued/generating.
  useEffect(() => {
    if (!activeJob) return;
    if (activeJob.status !== "queued" && activeJob.status !== "generating") return;
    const id = activeJob.id;
    if (activeIdRef.current !== id) activeIdRef.current = id;
    const t = setInterval(async () => {
      try {
        const g = await apiGet<Generation>(`/api/generations/${id}`);
        if (activeIdRef.current !== id) return;
        setActiveJob(g);
        if (g.status === "done" || g.status === "error") {
          clearInterval(t);
          loadRecent();
        }
      } catch {
        /* transient poll error */
      }
    }, 700);
    return () => clearInterval(t);
  }, [activeJob?.id, activeJob?.status]);

  const selectedVoice = useMemo(() => voices.find((v) => v.id === voiceId) || null, [voices, voiceId]);
  const baseModels = useMemo(() => (options?.models || []).filter((m) => m.kind === "base"), [options]);
  const customModel = useMemo(() => (options?.models || []).find((m) => m.id === options?.custom_voice_model), [options]);
  const chosenModel = options?.models.find((m) => m.id === (mode === "clone" ? modelId : options?.custom_voice_model));
  const voxcpmSelected = mode === "clone" && chosenModel?.backend === "voxcpm";

  const autoMatch = useMemo(() => {
    if (!selectedVoice) return { ref: null as VoiceReference | null, matched: false };
    return matchReference(selectedVoice.references, emotion, delivery);
  }, [selectedVoice, emotion, delivery]);

  const manualRef = useMemo(
    () => (referenceId ? selectedVoice?.references.find((r) => r.id === referenceId) || null : null),
    [referenceId, selectedVoice]
  );
  const effectiveRef = manualRef || autoMatch.ref;
  const refMatched = manualRef ? true : autoMatch.matched;

  const previewInstruction = useMemo(() => {
    if (!options) return "";
    const emo = options.emotions.find((e) => e.id === emotion)?.instruction || "";
    const del = options.deliveries.find((d) => d.id === delivery)?.instruction || "";
    const parts: string[] = [];
    if (emo) parts.push(`Emotion: ${emo}.`);
    if (del) parts.push(`Delivery: ${del}.`);
    if (!parts.length) return "";
    return parts.join(" ") + " Speak the line in Spanish naturally, fully acting out the requested style.";
  }, [options, emotion, delivery]);

  const setModeSafe = (next: "clone" | "preset") => {
    setMode(next);
    setFormError("");
  };

  // Surface the Current job card after submitting on mobile.
  const focusJob = () => {
    if (typeof window === "undefined" || window.innerWidth > 820) return;
    window.setTimeout(() => {
      document.getElementById("studio-current-job")?.scrollIntoView({
        behavior: "smooth",
        block: "start",
      });
    }, 60);
  };

  const submit = async () => {
    setFormError("");
    if (!text.trim()) {
      setFormError("Write some text to synthesize first.");
      return;
    }
    if (mode === "clone" && !voiceId) {
      setFormError("Choose a voice profile (or create one in the Voices tab).");
      return;
    }
    setSubmitting(true);
    try {
      const payload: any = {
        text,
        language,
        emotion,
        delivery,
        params,
        seed: seed === "" ? null : Number(seed),
      };
      if (mode === "clone") {
        payload.voice_id = voiceId;
        payload.reference_id = referenceId || null;
        payload.model_id = modelId;
      } else {
        payload.preset_speaker = speaker;
        payload.model_id = options?.custom_voice_model;
      }
      const gen = await apiPost<Generation>("/api/generations", payload);
      setActiveJob(gen);
      activeIdRef.current = gen.id;
      trackGeneration(gen);
      focusJob();
    } catch (e) {
      setFormError(errorMessage(e));
    } finally {
      setSubmitting(false);
    }
  };

  const regenerate = async () => {
    if (!activeJob) return;
    setFormError("");
    try {
      const gen = await apiPost<Generation>(`/api/generations/${activeJob.id}/regenerate`);
      setActiveJob(gen);
      activeIdRef.current = gen.id;
      trackGeneration(gen);
      focusJob();
    } catch (e) {
      setFormError(errorMessage(e));
    }
  };

  if (loadError) {
    return (
      <div className="page">
        <h1>Studio</h1>
        <Notice kind="error" title="Could not load options:">
          {loadError}
        </Notice>
      </div>
    );
  }
  if (!options) return <div className="page"><Spinner label="Loading studio…" /></div>;

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Studio</h1>
          <p className="sub">Generate a single line with voice cloning or a preset expressive speaker.</p>
        </div>
      </div>

      <div className="studio-grid">
        <section className="card">
          <div className="mode-tabs">
            <button className={mode === "clone" ? "tab active" : "tab"} onClick={() => setModeSafe("clone")}>
              <span className="tab-long">Cloned voice</span>
              <span className="tab-short">Cloned</span>{" "}
              <span className="tab-tag">Base</span>
            </button>
            <button className={mode === "preset" ? "tab active" : "tab"} onClick={() => setModeSafe("preset")}>
              <span className="tab-long">Preset speaker + instructions</span>
              <span className="tab-short">Preset</span>{" "}
              <span className="tab-tag">CustomVoice 1.7B</span>
            </button>
          </div>

          {mode === "clone" ? (
            <div className="form-grid">
              <label className="field">
                <span>Voice profile</span>
                <select value={voiceId} onChange={(e) => { setVoiceId(e.target.value); setReferenceId(""); }}>
                  {!voices.length && <option value="">No voices yet — create one in Voices</option>}
                  {voices.map((v) => (
                    <option key={v.id} value={v.id}>
                      {v.name} ({v.reference_count} ref{v.reference_count === 1 ? "" : "s"})
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>Reference recording</span>
                <select value={referenceId} onChange={(e) => setReferenceId(e.target.value)} disabled={!selectedVoice}>
                  <option value="">Auto — pick best tagged variant</option>
                  {selectedVoice?.references.map((r) => (
                    <option key={r.id} value={r.id}>
                      {describeRef(r)}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>Base model</span>
                <select value={modelId} onChange={(e) => setModelId(e.target.value)}>
                  {baseModels.map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.label} {m.installed ? "" : "— not installed"}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>Language</span>
                <select value={language} onChange={(e) => setLanguage(e.target.value)}>
                  {options.languages.map((l) => (
                    <option key={l} value={l}>{l}</option>
                  ))}
                </select>
              </label>
            </div>
          ) : (
            <div className="form-grid">
              <label className="field">
                <span>Preset speaker</span>
                <select value={speaker} onChange={(e) => setSpeaker(e.target.value)}>
                  {options.speakers.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.id} — {s.description}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>Language</span>
                <select value={language} onChange={(e) => setLanguage(e.target.value)}>
                  {options.languages.map((l) => (
                    <option key={l} value={l}>{l}</option>
                  ))}
                </select>
              </label>
              <div className="field span-2">
                <span>Model</span>
                <div className="readonly-box">
                  {customModel?.label || "CustomVoice 1.7B"}{" "}
                  {customModel && !customModel.installed && <span className="badge badge-warn">not installed</span>}
                </div>
              </div>
            </div>
          )}

          <label className="field">
            <span>
              Text <span className="dim">({text.length}/{options.max_text_chars})</span>
              {text.length > 0 && (
                <button
                  type="button"
                  className="btn btn-ghost btn-sm text-clear"
                  onClick={() => {
                    setText("");
                    setFormError("");
                  }}
                >
                  Clear
                </button>
              )}
            </span>
            <textarea
              rows={4}
              value={text}
              maxLength={options.max_text_chars}
              placeholder="Escribe la frase que quieres generar… / Type the line to synthesize…"
              onChange={(e) => setText(e.target.value)}
            />
          </label>

          <div className="form-grid">
            <label className="field">
              <span>Emotion</span>
              <select value={emotion} onChange={(e) => setEmotion(e.target.value)}>
                <option value="">None / neutral</option>
                {options.emotions.map((e) => (
                  <option key={e.id} value={e.id}>{e.label}</option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>Delivery</span>
              <select value={delivery} onChange={(e) => setDelivery(e.target.value)}>
                <option value="">None / neutral</option>
                {options.deliveries.map((d) => (
                  <option key={d.id} value={d.id}>{d.label}</option>
                ))}
              </select>
            </label>
          </div>

          {mode === "clone" ? (
            voxcpmSelected ? (
              <CollapsibleNotice
                kind="info"
                summary="VoxCPM2 engine: emotion/delivery are sent as a native (style) prefix. See details."
              >
                <strong>VoxCPM2 engine (optional):</strong> emotion and delivery are sent as a native{" "}
                <span className="mono">(style)</span> prefix, so the direction is applied even when no tagged reference
                variant matches. Output is 48 kHz, and the Qwen sampling parameters below do not apply (VoxCPM2 uses
                guidance scale and diffusion steps). CPU generation is noticeably slower than Qwen3-TTS — expect
                roughly 8–14× real time on this laptop.
              </CollapsibleNotice>
            ) : (
              <CollapsibleNotice
                kind={refMatched && (emotion || delivery) ? "success" : emotion || delivery ? "warn" : "info"}
                summary={
                  emotion || delivery
                    ? refMatched
                      ? `Direction applied via ${manualRef ? "manual" : "auto-matched"} reference variant.`
                      : "No matching emotion/delivery-tagged reference variant — direction may not be audible."
                    : "Base models clone from reference audio; emotion/delivery only pick a tagged variant."
                }
              >
                {emotion || delivery ? (
                  refMatched ? (
                    <>
                      <strong>Direction applied via reference variant:</strong>{" "}
                      {manualRef ? "manual reference override" : "auto-selected variant"} ({effectiveRef ? describeRef(effectiveRef) : "none"}). Base
                      models have no instruction channel, so the emotion/delivery is carried by the reference audio itself.
                    </>
                  ) : (
                    <>
                      <strong>No matching emotion/delivery-tagged reference variant.</strong> Base cloning has no instruction
                      channel, so the default reference{" "}
                      {autoMatch.ref ? `(${describeRef(autoMatch.ref)})` : ""} will be used and this direction may not be
                      audible. Add a tagged variant in <Link to="/voices">Voices</Link>, or use the CustomVoice 1.7B preset
                      mode for genuine instruction control.
                    </>
                  )
                ) : (
                  <>
                    Base models clone from reference audio and do not accept natural-language instructions. Emotion and
                    delivery here only select a matching tagged reference variant (if one exists).
                  </>
                )}
              </CollapsibleNotice>
            )
          ) : (
            <CollapsibleNotice
              kind={previewInstruction ? "success" : "info"}
              summary={
                previewInstruction
                  ? "CustomVoice 1.7B will receive the natural-language instruction below."
                  : "Select an emotion or delivery to build an instruction for CustomVoice 1.7B."
              }
            >
              {previewInstruction ? (
                <>
                  <strong>Genuine instruction sent to CustomVoice 1.7B:</strong> <span className="mono">{previewInstruction}</span>
                </>
              ) : (
                <>Select an emotion or delivery to build a natural-language instruction for CustomVoice 1.7B. Preset speakers cannot clone your own voice.</>
              )}
            </CollapsibleNotice>
          )}

          {chosenModel && !chosenModel.installed && (
            <Notice kind="error" title="Model not installed:">
              {chosenModel.id}. Run <span className="mono">{chosenModel.download_command}</span> and restart if needed.
            </Notice>
          )}

          {voxcpmSelected && chosenModel?.installed && chosenModel.available === false && (
            <Notice kind="error" title="VoxCPM2 engine package missing:">
              The <span className="mono">voxcpm</span> Python package is not installed in this environment. Run{" "}
              <span className="mono">scripts/install.sh --voxcpm</span> and restart the app.
            </Notice>
          )}

          <details className="advanced" open={showAdvanced} onToggle={(e) => setShowAdvanced((e.target as HTMLDetailsElement).open)}>
            <summary>Advanced sampling parameters & seed</summary>
            {voxcpmSelected && (
              <Notice kind="info">
                VoxCPM2 ignores the Qwen sampling parameters below (it runs with a fixed guidance scale of 2.0 and 10
                diffusion steps on CPU). Only <strong>seed</strong> still applies.
              </Notice>
            )}
            <div className="form-grid params-grid">
              <label className="field">
                <span>Temperature ({params.temperature})</span>
                <input
                  type="range" min={0.05} max={2} step={0.05} value={params.temperature ?? 0.9}
                  onChange={(e) => setParams({ ...params, temperature: Number(e.target.value) })}
                />
              </label>
              <label className="field">
                <span>Top-k ({params.top_k})</span>
                <input
                  type="range" min={0} max={200} step={1} value={params.top_k ?? 50}
                  onChange={(e) => setParams({ ...params, top_k: Number(e.target.value) })}
                />
              </label>
              <label className="field">
                <span>Top-p ({params.top_p})</span>
                <input
                  type="range" min={0.05} max={1} step={0.05} value={params.top_p ?? 1}
                  onChange={(e) => setParams({ ...params, top_p: Number(e.target.value) })}
                />
              </label>
              <label className="field">
                <span>Repetition penalty ({params.repetition_penalty})</span>
                <input
                  type="range" min={0.8} max={2} step={0.01} value={params.repetition_penalty ?? 1.05}
                  onChange={(e) => setParams({ ...params, repetition_penalty: Number(e.target.value) })}
                />
              </label>
              <label className="field">
                <span>Max new tokens</span>
                <input
                  type="number" min={32} max={4096} step={32} value={params.max_new_tokens ?? 1024}
                  onChange={(e) => setParams({ ...params, max_new_tokens: Number(e.target.value) })}
                />
              </label>
              <label className="field">
                <span>Seed (optional, for reproducibility)</span>
                <input
                  type="number" min={0} placeholder="Random"
                  value={seed}
                  onChange={(e) => setSeed(e.target.value)}
                />
              </label>
              <label className="checkbox">
                <input type="checkbox" checked={!!params.do_sample} onChange={(e) => setParams({ ...params, do_sample: e.target.checked })} />
                <span>Sample talker tokens (do_sample)</span>
              </label>
              <label className="checkbox">
                <input type="checkbox" checked={!!params.subtalker_dosample} onChange={(e) => setParams({ ...params, subtalker_dosample: e.target.checked })} />
                <span>Sample subtalker tokens</span>
              </label>
            </div>
            <button className="btn btn-ghost btn-sm" onClick={() => setParams({ ...options.default_params })}>Reset defaults</button>
          </details>

          {formError && <Notice kind="error">{formError}</Notice>}

          <div className="actions-row">
            <button className="btn btn-primary btn-lg generate-cta" onClick={submit} disabled={submitting || !text.trim()}>
              {submitting ? "Submitting…" : "Generate speech"}
            </button>
            <span className="dim cpu-hint">
              {voxcpmSelected
                ? "Runs on CPU, one job at a time. VoxCPM2 expects ~10–15× real time and ~15 GB peak RAM."
                : "Runs on CPU, one job at a time. Expect ~6–10× real time on the 0.6B Base model."}
            </span>
          </div>
        </section>

        <section className="stack">
          <div className="card" id="studio-current-job">
            <h2>Current job</h2>
            {!activeJob ? (
              <EmptyState title="No active generation">
                Write a line, choose a voice, and press <strong>Generate speech</strong>. Progress and timing will appear here.
              </EmptyState>
            ) : (
              <div className="job-card">
                <div className="job-head">
                  <span className="mono small">{activeJob.id.slice(0, 8)}</span>
                  <span className={`pill pill-${activeJob.status}`}>{activeJob.status}</span>
                </div>
                <div className="job-text">“{activeJob.text}”</div>
                <div className="job-meta">
                  <span>{activeJob.model_label}</span>
                  <span>{activeJob.preset_speaker ? `Preset: ${activeJob.preset_speaker}` : activeJob.voice_name || (activeJob.voice_id ? "Cloned voice" : "")}</span>
                  <span>{activeJob.language}</span>
                  {activeJob.emotion && <span>Emotion: {activeJob.emotion}</span>}
                  {activeJob.delivery && <span>Delivery: {activeJob.delivery}</span>}
                </div>
                {activeJob.effective_instruction && (
                  <div className="instruction-box">
                    <span className="dim">Instruction:</span> {activeJob.effective_instruction}
                  </div>
                )}
                {(activeJob.status === "queued" || activeJob.status === "generating") && (
                  <ProgressBar progress={activeJob.progress} stage={activeJob.stage} />
                )}
                {activeJob.status === "error" && (
                  <Notice kind="error" title="Generation failed:">{activeJob.error || "Unknown error"}</Notice>
                )}
                {activeJob.status === "done" && (
                  <>
                    <AudioPlayer
                      src={activeJob.audio_url || ""}
                      title={activeJob.text.slice(0, 60)}
                      linkTo="/"
                    />
                    <div className="metrics-grid">
                      <div><span>Duration</span><strong>{formatSeconds(activeJob.duration_sec)}</strong></div>
                      <div><span>Total wall</span><strong>{formatMs(activeJob.total_ms)}</strong></div>
                      <div><span>Prompt</span><strong>{formatMs(activeJob.prompt_ms)}</strong></div>
                      <div><span>Talker</span><strong>{formatMs(activeJob.talker_ms)}</strong></div>
                      <div><span>Decoder</span><strong>{formatMs(activeJob.decode_ms)}</strong></div>
                      <div><span>RTF</span><strong>{activeJob.rtf ?? "—"}×</strong></div>
                      <div><span>Tokens</span><strong>{activeJob.tokens ?? "—"}</strong></div>
                      <div><span>Peak RSS</span><strong>{activeJob.peak_rss_mb ? `${activeJob.peak_rss_mb} MB` : "—"}</strong></div>
                    </div>
                  </>
                )}
                <div className="actions-row">
                  <button className="btn btn-secondary" onClick={regenerate} disabled={activeJob.status === "queued" || activeJob.status === "generating"}>
                    Regenerate
                  </button>
                  <button className="btn btn-ghost" onClick={() => { setActiveJob(null); activeIdRef.current = null; }}>
                    Clear
                  </button>
                </div>
              </div>
            )}
          </div>

          <div className="card">
            <div className="card-head-row">
              <h2>Recent single lines</h2>
              <Link className="link" to="/history">All history →</Link>
            </div>
            {!recent.length ? (
              <div className="dim small">No generations yet.</div>
            ) : (
              <div className="mini-list">
                {recent.map((g) => (
                  <button
                    key={g.id}
                    className={`mini-item ${activeJob?.id === g.id ? "selected" : ""}`}
                    onClick={() => { setActiveJob(g); activeIdRef.current = g.id; }}
                  >
                    <span className={`pill pill-${g.status}`}>{g.status}</span>
                    <span className="mini-text">{g.text}</span>
                    {g.status === "done" && <span className="dim small">{formatSeconds(g.duration_sec)}</span>}
                  </button>
                ))}
              </div>
            )}
          </div>
        </section>
      </div>
    </div>
  );
}
