import { useEffect, useState } from "react";
import ReferenceAudio from "../components/ReferenceAudio";
import { apiDelete, apiGet, apiPatch, apiPost, apiPostForm, errorMessage } from "../api";
import { AudioPlayer, EmptyState, Notice, Spinner, useConfirm } from "../components/Common";
import { useStudioState } from "../context/StudioStateContext";
import type { Options, Voice, VoiceReference } from "../types";

const EMPTY_FORM = {
  name: "",
  description: "",
  speaker_name: "",
  language: "Spanish",
  transcript: "",
  emotion_tag: "",
  delivery_tag: "",
  is_default: true,
  x_vector_only: false,
};

export default function Voices() {
  const [voices, setVoices] = useState<Voice[]>([]);
  const [options, setOptions] = useState<Options | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [showCreate, setShowCreate] = useState(false);
  const [form, setForm] = useState({ ...EMPTY_FORM });
  const [recording, setRecording] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [creating, setCreating] = useState(false);
  const [expandedAdd, setExpandedAdd] = useState<string | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [editForm, setEditForm] = useState<any>({});
  const [transcribingId, setTranscribingId] = useState<string | null>(null);
  const confirm = useConfirm();
  const { pushToast } = useStudioState();

  const refresh = async () => {
    try {
      setVoices(await apiGet<Voice[]>("/api/voices"));
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    apiGet<Options>("/api/options").then(setOptions).catch(() => {});
    refresh();
  }, []);

  const createVoice = async (e: React.FormEvent) => {
    e.preventDefault();
    if (recording) return;
    setError("");
    if (!form.name.trim()) {
      setError("Voice name is required.");
      return;
    }
    const fd = new FormData();
    fd.append("name", form.name);
    fd.append("description", form.description);
    fd.append("speaker_name", form.speaker_name);
    fd.append("language", form.language);
    fd.append("transcript", form.transcript);
    fd.append("emotion_tag", form.emotion_tag);
    fd.append("delivery_tag", form.delivery_tag);
    fd.append("is_default", String(form.is_default));
    fd.append("x_vector_only", String(form.x_vector_only));
    if (file) fd.append("file", file);
    setCreating(true);
    try {
      await apiPostForm<Voice>("/api/voices", fd);
      setForm({ ...EMPTY_FORM });
      setFile(null);
      setShowCreate(false);
      await refresh();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setCreating(false);
    }
  };

  const deleteVoice = async (voice: Voice) => {
    const ok = await confirm({
      title: `Delete voice "${voice.name}"?`,
      message:
        "All its reference recordings are removed. Generations keep their audio but lose the voice link.",
      confirmLabel: "Delete",
      danger: true,
    });
    if (!ok) return;
    setError("");
    try {
      await apiDelete(`/api/voices/${voice.id}`);
      await refresh();
    } catch (e) {
      setError(errorMessage(e));
    }
  };

  const startEdit = (voice: Voice) => {
    setEditing(voice.id);
    setEditForm({ name: voice.name, speaker_name: voice.speaker_name, description: voice.description, language: voice.language });
  };

  const saveEdit = async (voiceId: string) => {
    setError("");
    try {
      await apiPatch(`/api/voices/${voiceId}`, editForm);
      setEditing(null);
      await refresh();
    } catch (e) {
      setError(errorMessage(e));
    }
  };

  const patchRef = async (ref: VoiceReference, fields: Record<string, any>) => {
    setError("");
    try {
      await apiPatch(`/api/references/${ref.id}`, fields);
      await refresh();
    } catch (e) {
      setError(errorMessage(e));
    }
  };

  const transcribeRef = async (ref: VoiceReference, alignSaved: boolean) => {
    if (transcribingId) return;
    if (!alignSaved && (ref.transcript || "").trim()) {
      const ok = await confirm({
        title: "Replace transcript with speech-to-text?",
        message: "The local STT model will listen to this clip and its recognized text will overwrite the current transcript. You can edit it afterwards.",
        confirmLabel: "Transcribe & save",
      });
      if (!ok) return;
    }
    setError("");
    setTranscribingId(ref.id);
    try {
      const qs = alignSaved
        ? "?align_to_saved_transcript=true&word_timestamps=false"
        : "?save=true&word_timestamps=false";
      await apiPost(`/api/references/${ref.id}/transcribe${qs}`);
      await refresh();
      pushToast({
        kind: "success",
        title: alignSaved ? "Saved transcript aligned" : "Transcript saved from speech-to-text",
        body: ref.original_filename || undefined,
      });
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setTranscribingId(null);
    }
  };

  const deleteRef = async (ref: VoiceReference) => {
    const ok = await confirm({
      title: "Delete this reference recording?",
      message: "The clip and its transcript are removed from the voice profile.",
      confirmLabel: "Delete",
      danger: true,
    });
    if (!ok) return;
    setError("");
    try {
      await apiDelete(`/api/references/${ref.id}`);
      await refresh();
    } catch (e) {
      setError(errorMessage(e));
    }
  };

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Voices</h1>
          <p className="sub">
            Build voice profiles from short reference recordings (3–15 s recommended, clean speech). Add multiple
            variants per voice — tag them with emotion/delivery so Base cloning can pick a matching performance.
          </p>
        </div>
        <button className="btn btn-primary" onClick={() => setShowCreate((v) => !v)}>
          {showCreate ? "Close form" : "+ New voice"}
        </button>
      </div>

      {error && <Notice kind="error">{error}</Notice>}

      {showCreate && (
        <form className="card" onSubmit={createVoice}>
          <h2>New voice profile</h2>
          <div className="form-grid">
            <label className="field">
              <span>Voice name *</span>
              <input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="e.g. Lucía — warm narrator" required />
            </label>
            <label className="field">
              <span>Speaker name</span>
              <input value={form.speaker_name} onChange={(e) => setForm({ ...form, speaker_name: e.target.value })} placeholder="Defaults to voice name" />
            </label>
            <label className="field span-2">
              <span>Description</span>
              <input value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} placeholder="Tone, age, use case…" />
            </label>
            <label className="field">
              <span>Primary language</span>
              <select value={form.language} onChange={(e) => setForm({ ...form, language: e.target.value })}>
                {(options?.languages || ["Spanish"]).map((l) => (
                  <option key={l} value={l}>{l}</option>
                ))}
              </select>
            </label>
            <ReferenceAudio file={file} onChange={setFile} onActive={setRecording} disabled={creating} />
            <label className="field span-2">
              <span>Transcript of the reference (exact words spoken — strongly improves cloning quality)</span>
              <textarea
                rows={2}
                value={form.transcript}
                onChange={(e) => setForm({ ...form, transcript: e.target.value })}
                placeholder="Escribe exactamente lo que se dice en la grabación de referencia."
              />
            </label>
            <label className="field">
              <span>Emotion tag (optional)</span>
              <select value={form.emotion_tag} onChange={(e) => setForm({ ...form, emotion_tag: e.target.value })}>
                <option value="">None / neutral</option>
                {(options?.emotions || []).map((e) => (
                  <option key={e.id} value={e.id}>{e.label}</option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>Delivery tag (optional)</span>
              <select value={form.delivery_tag} onChange={(e) => setForm({ ...form, delivery_tag: e.target.value })}>
                <option value="">None / neutral</option>
                {(options?.deliveries || []).map((d) => (
                  <option key={d.id} value={d.id}>{d.label}</option>
                ))}
              </select>
            </label>
            <label className="checkbox">
              <input type="checkbox" checked={form.is_default} onChange={(e) => setForm({ ...form, is_default: e.target.checked })} />
              <span>Use as default reference</span>
            </label>
            <label className="checkbox">
              <input type="checkbox" checked={form.x_vector_only} onChange={(e) => setForm({ ...form, x_vector_only: e.target.checked })} />
              <span>x-vector only mode (ignores transcript, lower fidelity — only if transcript is unavailable)</span>
            </label>
          </div>
          <div className="actions-row">
            <button className="btn btn-primary" type="submit" disabled={creating || recording}>
              {creating ? "Uploading & normalizing…" : "Create voice"}
            </button>
            <span className="dim small">Audio is converted locally with FFmpeg to mono 24 kHz WAV. Max 100 MB.</span>
          </div>
        </form>
      )}

      {loading ? (
        <Spinner label="Loading voices…" />
      ) : !voices.length ? (
        <EmptyState title="No voices yet">
          Create a voice profile and record or upload a short sample of your speech. You can add more
          variants later (for example a whisper or shouted take tagged with the matching delivery).
        </EmptyState>
      ) : (
        <div className="stack">
          {voices.map((voice) => (
            <section className="card voice-card" key={voice.id}>
              <div className="voice-head">
                {editing === voice.id ? (
                  <div className="form-grid grow">
                    <label className="field">
                      <span>Name</span>
                      <input value={editForm.name} onChange={(e) => setEditForm({ ...editForm, name: e.target.value })} />
                    </label>
                    <label className="field">
                      <span>Speaker name</span>
                      <input value={editForm.speaker_name} onChange={(e) => setEditForm({ ...editForm, speaker_name: e.target.value })} />
                    </label>
                    <label className="field">
                      <span>Language</span>
                      <select value={editForm.language} onChange={(e) => setEditForm({ ...editForm, language: e.target.value })}>
                        {(options?.languages || ["Spanish"]).map((l) => (
                          <option key={l} value={l}>{l}</option>
                        ))}
                      </select>
                    </label>
                    <label className="field span-2">
                      <span>Description</span>
                      <input value={editForm.description} onChange={(e) => setEditForm({ ...editForm, description: e.target.value })} />
                    </label>
                  </div>
                ) : (
                  <div className="grow">
                    <h2>{voice.name}</h2>
                    <div className="dim small">
                      Speaker: {voice.speaker_name || voice.name} · {voice.language} · {voice.reference_count} reference
                      {voice.reference_count === 1 ? "" : "s"}
                    </div>
                    {voice.description && <p className="voice-desc">{voice.description}</p>}
                  </div>
                )}
                <div className="btn-col">
                  {editing === voice.id ? (
                    <>
                      <button className="btn btn-primary btn-sm" onClick={() => saveEdit(voice.id)}>Save</button>
                      <button className="btn btn-ghost btn-sm" onClick={() => setEditing(null)}>Cancel</button>
                    </>
                  ) : (
                    <>
                      <button className="btn btn-secondary btn-sm" onClick={() => startEdit(voice)}>Edit</button>
                      <button className="btn btn-danger btn-sm" onClick={() => deleteVoice(voice)}>Delete</button>
                    </>
                  )}
                </div>
              </div>

              <div className="ref-list">
                {voice.references.map((ref) => (
                  <div className="ref-item" key={ref.id}>
                    <div className="ref-top">
                      <div className="ref-title">
                        <strong>{ref.original_filename || "reference.wav"}</strong>
                        <span className="dim small">
                          {" "}· {ref.duration_sec.toFixed(2)} s · {ref.sample_rate} Hz · uploaded {new Date(ref.created_at).toLocaleDateString()}
                        </span>
                        {ref.is_default && <span className="badge badge-accent">default</span>}
                        {ref.x_vector_only && <span className="badge badge-warn">x-vector only</span>}
                      </div>
                      <div className="ref-actions">
                        <button
                          className="btn btn-ghost btn-sm"
                          disabled={transcribingId === ref.id}
                          title="Listen to this clip with the local STT model and save what you hear as the transcript"
                          onClick={() => void transcribeRef(ref, false)}
                        >
                          {transcribingId === ref.id ? "Listening…" : "Transcribe"}
                        </button>
                        {(ref.transcript || "").trim() && (
                          <button
                            className="btn btn-ghost btn-sm"
                            disabled={transcribingId === ref.id}
                            title="Force-align the saved transcript: timestamp your exact words against this recording"
                            onClick={() => void transcribeRef(ref, true)}
                          >
                            Align transcript
                          </button>
                        )}
                        {!ref.is_default && (
                          <button className="btn btn-ghost btn-sm" onClick={() => patchRef(ref, { is_default: true })}>Set default</button>
                        )}
                        <button className="btn btn-danger btn-sm" onClick={() => deleteRef(ref)}>Delete</button>
                      </div>
                    </div>
                    <AudioPlayer src={ref.audio_url} title={ref.original_filename || "reference.wav"} />
                    <div className="ref-tag-row">
                      <label className="field compact-field">
                        <span className="dim small">Emotion tag</span>
                        <select
                          value={ref.emotion_tag || ""}
                          onChange={(e) => patchRef(ref, { emotion_tag: e.target.value })}
                        >
                          <option value="">None / neutral</option>
                          {(options?.emotions || []).map((e) => (
                            <option key={e.id} value={e.id}>{e.label}</option>
                          ))}
                        </select>
                      </label>
                      <label className="field compact-field">
                        <span className="dim small">Delivery tag</span>
                        <select
                          value={ref.delivery_tag || ""}
                          onChange={(e) => patchRef(ref, { delivery_tag: e.target.value })}
                        >
                          <option value="">None / neutral</option>
                          {(options?.deliveries || []).map((d) => (
                            <option key={d.id} value={d.id}>{d.label}</option>
                          ))}
                        </select>
                      </label>
                    </div>
                    <TranscriptField reference={ref} onSave={patchRef} />
                  </div>
                ))}
              </div>

              <div className="voice-foot">
                <button className="btn btn-secondary btn-sm" onClick={() => setExpandedAdd(expandedAdd === voice.id ? null : voice.id)}>
                  {expandedAdd === voice.id ? "Close" : "+ Add reference variant"}
                </button>
                {!voice.references.length && <span className="warn-text">No reference yet — record or upload one to use this voice.</span>}
              </div>

              {expandedAdd === voice.id && (
                <AddReferenceForm
                  voiceId={voice.id}
                  options={options}
                  onDone={async () => {
                    setExpandedAdd(null);
                    await refresh();
                  }}
                />
              )}
            </section>
          ))}
        </div>
      )}
    </div>
  );
}

/**
 * Reference transcript with explicit Save (mobile keyboards make onBlur-only
 * saving unreliable) plus onBlur auto-save for desktop convenience.
 */
function TranscriptField({
  reference,
  onSave,
}: {
  reference: VoiceReference;
  onSave: (ref: VoiceReference, fields: Record<string, any>) => Promise<void>;
}) {
  const [value, setValue] = useState(reference.transcript);
  const [savedFlash, setSavedFlash] = useState(false);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    setValue(reference.transcript);
  }, [reference.id, reference.transcript]);

  const dirty = value.trim() !== reference.transcript;

  const save = async () => {
    if (!dirty || saving) return;
    setSaving(true);
    try {
      await onSave(reference, { transcript: value.trim() });
      setSavedFlash(true);
      window.setTimeout(() => setSavedFlash(false), 2000);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="transcript-row">
      <label className="field compact-field grow">
        <span className="dim small">Transcript (editable)</span>
        <input
          value={value}
          placeholder="Exact words spoken in this recording…"
          onChange={(e) => setValue(e.target.value)}
          onBlur={() => {
            if (dirty) void save();
          }}
        />
      </label>
      <button
        type="button"
        className={`btn btn-sm ${dirty ? "btn-primary" : "btn-ghost"}`}
        disabled={!dirty || saving}
        onClick={() => void save()}
      >
        {saving ? "Saving…" : dirty ? "Save transcript" : savedFlash ? "Saved ✓" : "Saved"}
      </button>
    </div>
  );
}

function AddReferenceForm({ voiceId, options, onDone }: { voiceId: string; options: Options | null; onDone: () => void }) {
  const [transcript, setTranscript] = useState("");
  const [emotionTag, setEmotionTag] = useState("");
  const [deliveryTag, setDeliveryTag] = useState("");
  const [isDefault, setIsDefault] = useState(false);
  const [xVector, setXVector] = useState(false);
  const [recording, setRecording] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (recording) return;
    setError("");
    if (!file) {
      setError("Record or upload reference audio first.");
      return;
    }
    const fd = new FormData();
    fd.append("file", file);
    fd.append("transcript", transcript);
    fd.append("emotion_tag", emotionTag);
    fd.append("delivery_tag", deliveryTag);
    fd.append("is_default", String(isDefault));
    fd.append("x_vector_only", String(xVector));
    setBusy(true);
    try {
      await apiPostForm(`/api/voices/${voiceId}/references`, fd);
      onDone();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form className="subform" onSubmit={submit}>
      <h3>Add reference variant</h3>
      <div className="form-grid">
        <ReferenceAudio file={file} onChange={setFile} onActive={setRecording} disabled={busy} />
        <label className="field">
          <span>Emotion tag</span>
          <select value={emotionTag} onChange={(e) => setEmotionTag(e.target.value)}>
            <option value="">None / neutral</option>
            {(options?.emotions || []).map((e) => (
              <option key={e.id} value={e.id}>{e.label}</option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>Delivery tag</span>
          <select value={deliveryTag} onChange={(e) => setDeliveryTag(e.target.value)}>
            <option value="">None / neutral</option>
            {(options?.deliveries || []).map((d) => (
              <option key={d.id} value={d.id}>{d.label}</option>
            ))}
          </select>
        </label>
        <label className="field span-2">
          <span>Transcript of this variant</span>
          <textarea rows={2} value={transcript} onChange={(e) => setTranscript(e.target.value)} placeholder="Exact words spoken in this recording…" />
        </label>
        <label className="checkbox">
          <input type="checkbox" checked={isDefault} onChange={(e) => setIsDefault(e.target.checked)} />
          <span>Make default reference</span>
        </label>
        <label className="checkbox">
          <input type="checkbox" checked={xVector} onChange={(e) => setXVector(e.target.checked)} />
          <span>x-vector only mode</span>
        </label>
      </div>
      {error && <Notice kind="error">{error}</Notice>}
      <div className="actions-row">
        <button className="btn btn-primary btn-sm" type="submit" disabled={busy || recording}>{busy ? "Uploading…" : "Upload variant"}</button>
      </div>
    </form>
  );
}
