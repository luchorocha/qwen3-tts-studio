"""Typed request/response models for the public API.

These models are the single source for the OpenAPI contract: every field
carries a description, the constraints enforced by the service layer are
mirrored here, and response models list *all* fields the serializers emit
(``extra="allow"`` keeps unknown future fields flowing through instead of
dropping them).

Request fields deliberately stay plain ``str`` for closed vocabularies
(language, preset speaker): the documented ``enum`` values are canonical,
but the service layer still accepts case-insensitive spellings
(``"spanish"``, ``"ryan"``) and rejects unknown values with HTTP 400,
exactly as before. Response fields can safely use ``Literal`` enums
because the database only ever stores canonical values.
"""
from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import Path
from pydantic import BaseModel, ConfigDict, Field

from .config import (
    CUSTOM_VOICE_SPEAKERS,
    DEFAULT_PARAMS,
    MAX_TEXT_CHARS,
    MODEL_REGISTRY,
    PARAM_LIMITS,
    SUPPORTED_LANGUAGES,
)
from .directions import DELIVERIES, EMOTIONS

# --------------------------------------------------------------------------
# Closed vocabularies (mirrored from config/directions so docs cannot drift)
# --------------------------------------------------------------------------

LANGUAGES = list(SUPPORTED_LANGUAGES)
SPEAKERS = [s["id"] for s in CUSTOM_VOICE_SPEAKERS]
EMOTION_IDS = [e["id"] for e in EMOTIONS]
DELIVERY_IDS = [d["id"] for d in DELIVERIES]
BASE_MODEL_IDS = [mid for mid, m in MODEL_REGISTRY.items() if m.get("kind") == "base"]
ALL_MODEL_IDS = list(MODEL_REGISTRY)

LANGUAGE_ENUM = {"enum": LANGUAGES}
SPEAKER_ENUM = {"enum": SPEAKERS}

LANGUAGE_DESC = (
    "Language name, case-insensitive (canonicalised server-side). One of: "
    + ", ".join(LANGUAGES)
    + ". 'Auto' lets the model detect the language. See `GET /api/options`."
)
EMOTION_DESC = (
    "Emotion/direction preset — one of the ids from `GET /api/options` "
    f"({', '.join(EMOTION_IDS)}), '' for neutral, or any free-form text. "
    "CustomVoice and VoxCPM2 turn it into a real style instruction; Qwen "
    "Base cloning only uses it to pick a reference recording tagged with "
    "the same `emotion_tag` (falling back to the default reference)."
)
DELIVERY_DESC = (
    "Delivery preset — one of the ids from `GET /api/options` "
    f"({', '.join(DELIVERY_IDS)}), '' for normal delivery, or any free-form "
    "text. Same semantics as `emotion`: a real instruction for "
    "CustomVoice/VoxCPM2, tag-based reference selection for Qwen Base."
)
SPEAKER_DESC = (
    "CustomVoice preset speaker, case-insensitive (canonicalised "
    "server-side). One of: " + ", ".join(SPEAKERS) + ". Requires the "
    "`Qwen3-TTS-12Hz-1.7B-CustomVoice` model to be installed."
)
MODEL_ID_DESC = (
    "Model registry id (see `GET /api/options` for installed/available "
    "state). Cloning requires a Base model (" + ", ".join(BASE_MODEL_IDS)
    + "); preset speakers require `Qwen3-TTS-12Hz-1.7B-CustomVoice`. "
    "Omit to use the app-wide default for the requested mode."
)
TEXT_DESC = f"Text to synthesize (1–{MAX_TEXT_CHARS} characters after trimming whitespace)."
SEED_DESC = "Optional deterministic seed, 0–2147483647. Omit or null for randomised output."

# Path-parameter aliases so every operation documents its ids consistently.
GenerationId = Annotated[str, Path(description="Generation ID returned by `POST /api/generations` (201) or by `GET /api/generations`.")]
VoiceId = Annotated[str, Path(description="Voice profile ID returned by `POST /api/voices` (201) or by `GET /api/voices`.")]
ReferenceId = Annotated[str, Path(description="Reference recording ID, nested under its voice in `GET /api/voices/{voice_id}`.")]
ProjectId = Annotated[str, Path(description="Dialogue project ID returned by `POST /api/projects` (201) or by `GET /api/projects`.")]
CharacterId = Annotated[str, Path(description="Character ID within a dialogue project.")]
LineId = Annotated[str, Path(description="Dialogue line ID within a project.")]
ExportId = Annotated[str, Path(description="Export ID returned by `POST /api/projects/{project_id}/combine` (201).")]


class _Response(BaseModel):
    """Response models pass through any extra keys the serializers add."""

    model_config = ConfigDict(extra="allow")


# --------------------------------------------------------------------------
# Shared pieces
# --------------------------------------------------------------------------

class ErrorResponse(_Response):
    detail: str = Field(description="Human-readable error message. Validation failures (422) use FastAPI's `HTTPValidationError` shape instead.")


class DeleteResult(_Response):
    deleted: bool = Field(description="Always `true` on success.")
    id: str = Field(description="ID of the deleted resource.")


class GenerationParams(_Response):
    """Sampling parameters for Qwen3-TTS generation.

    Every field is optional: omitted fields (or explicit nulls) fall back
    to the defaults published by `GET /api/options`. Unknown keys are
    rejected with HTTP 400 by the service layer. VoxCPM2 ignores all of
    these (fixed guidance) except `seed`.
    """

    do_sample: bool | None = Field(DEFAULT_PARAMS["do_sample"], description="Sample tokens instead of greedy decoding.")
    temperature: float | None = Field(
        DEFAULT_PARAMS["temperature"], ge=PARAM_LIMITS["temperature"][0], le=PARAM_LIMITS["temperature"][1],
        description="Sampling temperature; lower is more deterministic.")
    top_k: int | None = Field(
        DEFAULT_PARAMS["top_k"], ge=PARAM_LIMITS["top_k"][0], le=PARAM_LIMITS["top_k"][1],
        description="Keep only the top-k candidate tokens per step (0 disables the cutoff in the engine).")
    top_p: float | None = Field(
        DEFAULT_PARAMS["top_p"], ge=PARAM_LIMITS["top_p"][0], le=PARAM_LIMITS["top_p"][1],
        description="Nucleus sampling mass;<1.0 truncates the token tail.")
    repetition_penalty: float | None = Field(
        DEFAULT_PARAMS["repetition_penalty"], ge=PARAM_LIMITS["repetition_penalty"][0], le=PARAM_LIMITS["repetition_penalty"][1],
        description="Penalty >1 discourages repeated tokens/phrases.")
    max_new_tokens: int | None = Field(
        DEFAULT_PARAMS["max_new_tokens"], ge=PARAM_LIMITS["max_new_tokens"][0], le=PARAM_LIMITS["max_new_tokens"][1],
        description="Cap on generated speech tokens (≈50 tokens per second of audio); longer text needs a higher cap.")
    subtalker_dosample: bool | None = Field(DEFAULT_PARAMS["subtalker_dosample"], description="Enable sampling in the subtalker (prosody) stage.")
    subtalker_temperature: float | None = Field(
        DEFAULT_PARAMS["subtalker_temperature"], ge=PARAM_LIMITS["subtalker_temperature"][0], le=PARAM_LIMITS["subtalker_temperature"][1],
        description="Subtalker sampling temperature.")
    subtalker_top_k: int | None = Field(
        DEFAULT_PARAMS["subtalker_top_k"], ge=PARAM_LIMITS["subtalker_top_k"][0], le=PARAM_LIMITS["subtalker_top_k"][1],
        description="Subtalker top-k cutoff.")
    subtalker_top_p: float | None = Field(
        DEFAULT_PARAMS["subtalker_top_p"], ge=PARAM_LIMITS["subtalker_top_p"][0], le=PARAM_LIMITS["subtalker_top_p"][1],
        description="Subtalker nucleus-sampling mass.")
    seed: int | None = Field(
        None, ge=0, le=2**31 - 1,
        description="Seed embedded in stored line parameters. For `POST /api/generations` prefer the top-level `seed` field.")


def params_as_dict(params: GenerationParams | None) -> dict:
    """Partial params dict for the service layer (unset/null = use defaults)."""
    if params is None:
        return {}
    return params.model_dump(exclude_unset=True, exclude_none=True)


# --------------------------------------------------------------------------
# Voices
# --------------------------------------------------------------------------

class VoiceReferenceResponse(_Response):
    id: str = Field(description="Reference recording ID.")
    voice_id: str | None = Field(None, description="ID of the owning voice profile.")
    original_filename: str | None = Field(None, description="Filename of the original upload (before normalisation).")
    duration_sec: float | None = Field(None, description="Duration of the normalised reference, in seconds (0.5–120 accepted; 3–15 recommended).")
    sample_rate: int | None = Field(None, description="Sample rate of the normalised reference (24000 Hz mono PCM16).")
    transcript: str | None = Field(None, description="Exact spoken words of the reference clip; upload the precise transcript for best cloning fidelity.")
    emotion_tag: str | None = Field(None, description="Emotion preset this take was recorded in; used for tag-based selection with Qwen Base models.")
    delivery_tag: str | None = Field(None, description="Delivery preset this take was recorded in; used for tag-based selection with Qwen Base models.")
    is_default: bool | None = Field(None, description="Whether this is the voice's default reference (one per voice).")
    x_vector_only: bool | None = Field(None, description="Speaker-embedding-only mode: ignores the transcript (lower fidelity fallback).")
    created_at: str | None = Field(None, description="ISO 8601 UTC creation timestamp.")
    audio_url: str = Field(description="Relative URL streaming the normalised WAV (supports HTTP Range/seeking).")
    download_url: str = Field(description="Same WAV as an attachment download.")
    voice_name: str | None = Field(None, description="Owning voice's display name; present when nested inside a voice.")


class VoiceResponse(_Response):
    id: str = Field(description="Voice profile ID.")
    name: str | None = Field(None, description="Display name (max 80 chars).")
    description: str | None = Field(None, description="Free-form notes about the voice.")
    speaker_name: str | None = Field(None, description="Speaker name used in prompts/exports (defaults to `name`).")
    language: str | None = Field(None, description="Primary language of this voice (one of the `GET /api/options` languages).")
    created_at: str | None = Field(None, description="ISO 8601 UTC creation timestamp.")
    updated_at: str | None = Field(None, description="ISO 8601 UTC last-update timestamp.")
    references: list[VoiceReferenceResponse] | None = Field(None, description="Reference recordings, default first.")
    reference_count: int | None = Field(None, description="Number of reference recordings (== len(references)).")


# --------------------------------------------------------------------------
# Generations
# --------------------------------------------------------------------------

class GenerationResponse(_Response):
    id: str = Field(description="Generation/job ID. Use it to poll `GET /api/generations/{id}` and to fetch audio.")
    status: Literal["queued", "generating", "done", "error"] = Field(description="Job lifecycle: `queued` → `generating` → `done` | `error`.")
    text: str = Field(description="The exact text that was (or will be) synthesized.")
    model_id: str = Field(description="Registry model that ran (or will run) this job.")
    progress: float = Field(description="0.0–1.0 completion fraction (token-based while generating).")
    stage: str = Field(description="Current stage id, e.g. `queued`, `starting`, `loading_model`, `preparing`, `preparing_voice`, `generating`, `decoding`, `done`, `error`, `cancelled`, `interrupted`, `idle`.")
    kind: Literal["single", "line"] | None = Field(None, description="`single` = standalone take (Studio/History); `line` = a dialogue line's take.")
    project_id: str | None = Field(None, description="Owning dialogue project, for line takes.")
    line_id: str | None = Field(None, description="Owning dialogue line, for line takes.")
    voice_id: str | None = Field(None, description="Cloned voice profile used; null for preset-speaker takes.")
    reference_id: str | None = Field(None, description="Reference recording actually used (explicit choice or auto-selected tag match).")
    preset_speaker: str | None = Field(None, description="CustomVoice preset speaker; empty string for cloned takes.")
    device: str | None = Field(None, description="Device the job ran on (`cpu` in the tested configuration).")
    language: str | None = Field(None, description="Canonical language name used for this take.")
    emotion: str | None = Field(None, description="Requested emotion preset/free-form direction.")
    delivery: str | None = Field(None, description="Requested delivery preset/free-form direction.")
    effective_instruction: str | None = Field(
        None, description="Natural-language instruction actually sent to the model. Populated for CustomVoice (and translated to a style prefix for VoxCPM2); empty for Qwen Base clones, which have no instruction channel.")
    params: GenerationParams | None = Field(None, description="Effective sampling parameters (defaults merged in at submission).")
    error: str | None = Field(None, description="Failure reason when `status` is `error` (including `Cancelled by user`); null otherwise.")
    audio_path: str | None = Field(None, description="Server-side relative WAV path once done; prefer `audio_url` in clients.")
    duration_sec: float | None = Field(None, description="Generated audio duration in seconds.")
    load_ms: float | None = Field(None, description="Model-load time in ms (0 when already loaded).")
    prompt_ms: float | None = Field(None, description="Reference/prompt encoding time in ms.")
    talker_ms: float | None = Field(None, description="Speech-token generation time in ms.")
    decode_ms: float | None = Field(None, description="Audio decoding time in ms.")
    total_ms: float | None = Field(None, description="Total wall-clock generation time in ms (excludes queue wait).")
    rtf: float | None = Field(None, description="Real-time factor: wall time ÷ audio duration. CPU values of 6–14 are normal.")
    tokens: int | None = Field(None, description="Speech tokens generated so far.")
    peak_rss_mb: float | None = Field(None, description="Peak worker memory (RSS) in MB during this job.")
    seed: int | None = Field(None, description="Seed used for this take, if one was supplied.")
    created_at: str | None = Field(None, description="ISO 8601 UTC submission timestamp.")
    started_at: str | None = Field(None, description="ISO 8601 UTC timestamp when the worker picked the job up.")
    finished_at: str | None = Field(None, description="ISO 8601 UTC completion/failure timestamp.")
    audio_url: str | None = Field(None, description="Relative WAV stream URL; non-null only when `status` is `done` (supports HTTP Range/seeking).")
    download_url: str | None = Field(None, description="Same WAV as an attachment download; non-null only when `done`.")
    model_label: str | None = Field(None, description="Human-readable model label from the registry.")
    model_kind: str | None = Field(None, description="`base` (cloning) or `custom_voice` (preset speakers).")
    voice_name: str | None = Field(None, description="Cloned voice's display name; only populated in history list responses.")


class HistoryResponse(_Response):
    items: list[GenerationResponse] = Field(description="Page of generations, newest first.")
    total: int = Field(description="Total matching generations across all pages.")


# --------------------------------------------------------------------------
# Dialogue projects
# --------------------------------------------------------------------------

class CharacterResponse(_Response):
    id: str = Field(description="Character ID.")
    project_id: str | None = Field(None, description="Owning project ID.")
    name: str | None = Field(None, description="Character display name (max 80 chars).")
    voice_id: str | None = Field(None, description="Cloned voice backing this character; null when a preset speaker is used.")
    preset_speaker: str | None = Field(None, description="CustomVoice preset speaker; empty string when a cloned voice is used. Exactly one of `voice_id`/`preset_speaker` is set.")
    color: str | None = Field(None, description="UI accent colour (hex, e.g. `#6366f1`).")
    created_at: str | None = Field(None, description="ISO 8601 UTC creation timestamp.")


class LineResponse(_Response):
    id: str = Field(description="Line ID.")
    project_id: str | None = Field(None, description="Owning project ID.")
    position: int | None = Field(None, description="Zero-based order of the line in the dialogue.")
    character_id: str | None = Field(None, description="Speaking character; null until one is assigned (required before generation).")
    text: str | None = Field(None, description="Line text (may be empty while drafting; max 800 chars).")
    language: str | None = Field(None, description="Canonical language name for this line.")
    emotion: str | None = Field(None, description="Requested emotion preset/free-form direction.")
    delivery: str | None = Field(None, description="Requested delivery preset/free-form direction.")
    params: GenerationParams | None = Field(None, description="Per-line sampling parameters (may embed a `seed`).")
    model_id: str | None = Field(None, description="Model recorded on the line (informational).")
    status: Literal["pending", "queued", "generating", "done", "error"] | None = Field(None, description="Line generation state; `pending` = not generated (or edited since).")
    progress: float | None = Field(None, description="0.0–1.0 progress of the current take.")
    stage: str | None = Field(None, description="Current stage id (see `Generation.stage`).")
    current_generation_id: str | None = Field(None, description="ID of the generation backing the current audio, if any.")
    current_generation: GenerationResponse | None = Field(None, description="Full current take (params, timings, instruction, errors), if one exists.")
    audio_url: str | None = Field(None, description="WAV stream URL of the current take; non-null when it is `done`.")
    download_url: str | None = Field(None, description="Same WAV as an attachment download.")
    created_at: str | None = Field(None, description="ISO 8601 UTC creation timestamp.")
    updated_at: str | None = Field(None, description="ISO 8601 UTC last-update timestamp.")


class ExportLineResponse(_Response):
    position: int | None = Field(None, description="One-based line number in the export.")
    line_id: str | None = Field(None, description="Dialogue line ID.")
    character: str | None = Field(None, description="Character name at export time.")
    voice_name: str | None = Field(None, description="Cloned voice name, or `Preset: <speaker>`.")
    voice_type: str | None = Field(None, description="`cloned` or `preset`.")
    preset_speaker: str | None = Field(None, description="Preset speaker, if any.")
    text: str | None = Field(None, description="Synthesized text.")
    language: str | None = Field(None, description="Language used.")
    emotion: str | None = Field(None, description="Emotion direction used.")
    delivery: str | None = Field(None, description="Delivery direction used.")
    instruction: str | None = Field(None, description="Effective instruction sent to the model (may be empty for Qwen Base).")
    generation_id: str | None = Field(None, description="Generation that produced this line's audio.")
    model_id: str | None = Field(None, description="Model that produced this line's audio.")
    duration_sec: float | None = Field(None, description="Line audio duration in seconds.")
    generation_ms: float | None = Field(None, description="Generation wall time in ms.")
    rtf: float | None = Field(None, description="Real-time factor for this line.")
    zip_name: str | None = Field(None, description="Path of this line's WAV inside the ZIP (`lines/NN_character.wav`).")


class ExportProjectRef(_Response):
    id: str | None = None
    title: str | None = None
    description: str | None = None


class ExportManifest(_Response):
    export_id: str | None = Field(None, description="Export ID (matches the response `id`).")
    created_at: str | None = Field(None, description="ISO 8601 UTC export timestamp.")
    project: ExportProjectRef | None = Field(None, description="Project snapshot at export time.")
    silence_sec: float | None = Field(None, description="Silence inserted between lines in the combined WAV.")
    sample_rate: int | None = Field(None, description="Combined WAV sample rate (24000).")
    duration_sec: float | None = Field(None, description="Combined WAV duration in seconds.")
    line_count: int | None = Field(None, description="Number of exported lines.")
    lines: list[ExportLineResponse] | None = Field(None, description="Per-line manifest entries, in dialogue order.")


class ProjectExportResponse(_Response):
    id: str = Field(description="Export ID — use it with the export audio/download endpoints.")
    project_id: str | None = Field(None, description="Owning project ID.")
    file_path: str | None = Field(None, description="Server-side path of the combined WAV (local app; prefer `audio_url`).")
    zip_path: str | None = Field(None, description="Server-side path of the ZIP archive (prefer `zip_url`).")
    silence_sec: float | None = Field(None, description="Silence between lines in this export, in seconds.")
    duration_sec: float | None = Field(None, description="Combined WAV duration in seconds.")
    manifest: ExportManifest | None = Field(None, description="Export manifest (also shipped as `manifest.json` inside the ZIP).")
    created_at: str | None = Field(None, description="ISO 8601 UTC export timestamp.")
    audio_url: str = Field(description="Relative URL streaming the combined dialogue WAV (24 kHz mono; supports HTTP Range).")
    download_url: str = Field(description="ZIP archive download URL (same as `zip_url`).")
    zip_url: str = Field(description="ZIP download: `dialogue.wav` + `lines/NN_character.wav` + `manifest.json` + `README.txt`.")


class ProjectSummaryResponse(_Response):
    id: str = Field(description="Project ID.")
    title: str | None = Field(None, description="Project title (max 120 chars).")
    description: str | None = Field(None, description="Free-form project notes.")
    base_model_id: str | None = Field(None, description="Base cloning model used for cloned characters in this project.")
    silence_sec: float | None = Field(None, description="Default silence between lines when combining (0–10 s).")
    created_at: str | None = Field(None, description="ISO 8601 UTC creation timestamp.")
    updated_at: str | None = Field(None, description="ISO 8601 UTC last-update timestamp.")
    character_count: int | None = Field(None, description="Number of characters (summary lists only).")
    line_count: int | None = Field(None, description="Number of lines (summary lists only).")
    done_count: int | None = Field(None, description="Lines with finished audio (summary lists only).")


class ProjectDetailResponse(_Response):
    id: str = Field(description="Project ID.")
    title: str | None = Field(None, description="Project title (max 120 chars).")
    description: str | None = Field(None, description="Free-form project notes.")
    base_model_id: str | None = Field(None, description="Base cloning model used for cloned characters in this project.")
    silence_sec: float | None = Field(None, description="Default silence between lines when combining (0–10 s).")
    created_at: str | None = Field(None, description="ISO 8601 UTC creation timestamp.")
    updated_at: str | None = Field(None, description="ISO 8601 UTC last-update timestamp.")
    characters: list[CharacterResponse] | None = Field(None, description="Cast, in creation order.")
    lines: list[LineResponse] | None = Field(None, description="Dialogue lines, in spoken order, each with its current take.")
    exports: list[ProjectExportResponse] | None = Field(None, description="Past combine/export results, newest first.")


class ProjectGenerateResponse(_Response):
    generations: list[GenerationResponse] = Field(description="Newly queued generation jobs (201 semantics per line).")
    skipped: list[str] = Field(description="Line IDs skipped because already queued/generating (or claimed concurrently).")


# --------------------------------------------------------------------------
# Speech-to-text (transcription)
# --------------------------------------------------------------------------

class WordTimestamp(_Response):
    word: str = Field(description="Recognized word, trimmed. Note CJK languages have no spaces between words in `text`; the authoritative transcript is `TranscriptionResponse.text`.")
    start: float = Field(description="Word start time in seconds from the start of the audio (DTW-aligned, typically accurate to ~0.1–0.3 s on clean speech).")
    end: float = Field(description="Word end time in seconds.")
    probability: float | None = Field(None, description="Word confidence 0.0–1.0 from the DTW alignment.")


class TranscriptionSegment(_Response):
    start: float = Field(description="Segment start time in seconds.")
    end: float = Field(description="Segment end time in seconds.")
    text: str = Field(description="Segment transcript text.")
    words: list[WordTimestamp] | None = Field(None, description="Word-level timestamps when `word_timestamps` was enabled; otherwise null/absent.")


class TranscriptionResponse(_Response):
    text: str = Field(description="Full transcript, segments joined. This is the authoritative text to reuse (e.g. as a voice reference transcript).")
    language: str = Field(description="Detected (or requested) Whisper language code, e.g. `es`, `en`.")
    language_probability: float | None = Field(None, description="Language-identification confidence 0.0–1.0.")
    duration_sec: float | None = Field(None, description="Decoded audio duration in seconds.")
    segments: list[TranscriptionSegment] = Field(description="Utterance segments in order, each with its words' timestamps.")
    words: list[WordTimestamp] | None = Field(None, description="All words flattened in spoken order (convenience view of segments[].words).")
    model_id: str = Field(description="STT model registry id that ran (see `stt_models` in `/api/options`).")
    load_ms: float | None = Field(None, description="Model load time in ms (0 when already loaded).")
    transcribe_ms: float | None = Field(None, description="Transcription wall time in ms (excludes any queue wait behind TTS jobs).")
    peak_rss_mb: float | None = Field(None, description="Peak worker memory in MB.")
    alignment_mode: Literal["recognition", "forced"] | None = Field(
        None, description="`recognition` = free ASR decode. `forced` = the caller supplied the known transcript (`provided_text`) and word timestamps were aligned to *those* words: Whisper still recognises the audio for timing, then sequence alignment maps each supplied word onto the matched recognized word's time span (unmatched words are interpolated between neighbours). The returned `text` is the supplied transcript verbatim.")
    provided_text: str | None = Field(None, description="The caller-supplied original transcript that was forced-aligned, when `alignment_mode` is `forced`; null for free recognition.")
    source_type: str | None = Field(None, description="`upload`, `reference` or `generation` — what was transcribed.")
    source_id: str | None = Field(None, description="Reference/generation ID for by-id sources; null for direct uploads.")
    applied_to_reference: bool | None = Field(None, description="Reference transcription only: whether `text` was also stored as that reference's transcript (`save=true`).")


class STTLanguageInfo(_Response):
    code: str = Field(description="Whisper language code (`es`, `en`, …).")
    name: str = Field(description="App language name accepted as `language` input (`Spanish`, …).")


class STTModelInfo(_Response):
    id: str = Field(description="STT registry id — pass as `model_id` to transcription endpoints.")
    repo_id: str | None = Field(None, description="Hugging Face repo id (CTranslate2 conversion, `Systran/faster-whisper-*`).")
    size: str | None = Field(None, description="Parameter-count label.")
    label: str | None = Field(None, description="Human-readable label.")
    description: str | None = Field(None, description="Accuracy/speed notes for this tier.")
    default: bool | None = Field(None, description="Shipped default STT model (used when `model_id` is omitted).")
    approx_download_mb: float | None = Field(None, description="Approximate weight download size in MB.")
    approx_ram_gb: float | None = Field(None, description="Approximate peak RAM in GB (int8 on CPU).")
    path: str | None = Field(None, description="Local directory the weights are expected in.")
    installed: bool | None = Field(None, description="Weights present on disk (`config.json` + `model.bin`).")
    downloaded_size_mb: float | None = Field(None, description="Actual on-disk size in MB (0 when not installed).")
    engine_package_installed: bool | None = Field(None, description="faster-whisper/ctranslate2/av importable in this environment (see `scripts/install.sh --no-stt`).")
    available: bool | None = Field(None, description="`installed` and engine package present — the model can run.")
    download_command: str | None = Field(None, description="Shell command that downloads these weights.")


# --------------------------------------------------------------------------
# System
# --------------------------------------------------------------------------

class DirectionOption(_Response):
    id: str = Field(description="Preset id accepted in `emotion`/`delivery` fields and reference tags.")
    label: str = Field(description="Human-readable label.")
    instruction: str = Field(description="Natural-language instruction this preset expands to for CustomVoice.")


class SpeakerInfo(_Response):
    id: str = Field(description="Preset speaker id accepted as `preset_speaker`.")
    description: str | None = Field(None, description="Voice character description.")
    native_language: str | None = Field(None, description="Speaker's strongest language/dialect.")


class ModelInfo(_Response):
    id: str = Field(description="Registry model id — pass this as `model_id`/`base_model_id`.")
    repo_id: str | None = Field(None, description="Hugging Face repo id the weights were downloaded from.")
    kind: Literal["base", "custom_voice"] | None = Field(None, description="`base` = voice cloning; `custom_voice` = preset speakers with real instructions.")
    backend: str | None = Field(None, description="Engine package: `qwen3_tts` or `voxcpm`.")
    size: str | None = Field(None, description="Parameter-count label, e.g. `0.6B`.")
    label: str | None = Field(None, description="Human-readable model label.")
    description: str | None = Field(None, description="Longer model description, including capability caveats.")
    supports_clone: bool | None = Field(None, description="Can clone voices from reference recordings.")
    supports_instruct: bool | None = Field(None, description="Has a native instruction/style channel (CustomVoice; VoxCPM2 style prefixes are applied via emotion/delivery, see `description`).")
    default: bool | None = Field(None, description="Shipped registry default flag (informational; see `is_default` for the live setting).")
    experimental: bool | None = Field(None, description="True for engines not yet fully validated on CPU (VoxCPM2).")
    approx_download_mb: float | None = Field(None, description="Approximate weight download size in MB.")
    approx_ram_gb: float | None = Field(None, description="Observed peak RAM in GB on the reference laptop.")
    approx_rtf: float | None = Field(None, description="Approximate real-time factor on the reference CPU.")
    path: str | None = Field(None, description="Local directory the weights are expected in.")
    installed: bool | None = Field(None, description="Weights present on disk (`config.json` + `model.safetensors`).")
    downloaded_size_mb: float | None = Field(None, description="Actual on-disk size in MB (0 when not installed).")
    engine_package_installed: bool | None = Field(None, description="Backend Python package importable in this environment.")
    available: bool | None = Field(None, description="`installed` and engine package present — the model can run.")
    is_default: bool | None = Field(None, description="Currently the app-wide default Base model (user-settable, persists across restarts).")
    download_command: str | None = Field(None, description="Shell command that downloads these weights.")


class OptionsResponse(_Response):
    emotions: list[DirectionOption] | None = Field(None, description="Emotion presets usable as `emotion` / `emotion_tag`.")
    deliveries: list[DirectionOption] | None = Field(None, description="Delivery presets usable as `delivery` / `delivery_tag`.")
    languages: list[str] | None = Field(None, description="Accepted language names (case-insensitive).")
    speakers: list[SpeakerInfo] | None = Field(None, description="CustomVoice preset speakers.")
    default_params: GenerationParams | None = Field(None, description="Default sampling parameters merged into every job.")
    param_limits: dict[str, list[float]] | None = Field(None, description="Allowed `[min, max]` range per numeric sampling parameter.")
    models: list[ModelInfo] | None = Field(None, description="Model registry with installed/available state.")
    default_base_model: str | None = Field(None, description="App-wide default Base cloning model id.")
    custom_voice_model: str | None = Field(None, description="Model id required for preset speakers.")
    max_text_chars: int | None = Field(None, description="Maximum accepted text length per generation/line.")
    threads: int | None = Field(None, description="PyTorch CPU threads the worker is configured with.")
    device: str | None = Field(None, description="Configured inference device (`cpu` in the tested configuration).")
    models_dir: str | None = Field(None, description="Directory holding local model weights.")
    stt_models: list[STTModelInfo] | None = Field(None, description="Speech-to-text model registry with installed/available state (faster-whisper/CTranslate2, runs in the same worker).")
    default_stt_model: str | None = Field(None, description="STT model used when a transcription request omits `model_id`.")
    stt_languages: list[STTLanguageInfo] | None = Field(None, description="Languages accepted by transcription endpoints, as Whisper codes + app names.")


class HealthResponse(_Response):
    status: Literal["ok"] = Field(description="Always `ok` when the API process is answering.")
    worker_alive: bool | None = Field(None, description="Inference worker subprocess is running.")
    worker_model: str | None = Field(None, description="Model currently loaded in the worker, if any.")
    scheduler_active: bool | None = Field(None, description="Generation scheduler loop is running.")
    queued_count: int | None = Field(None, description="Jobs waiting in the queue.")
    generating_count: int | None = Field(None, description="Jobs currently generating (0 or 1).")
    active_generation_id: str | None = Field(None, description="Generation the worker is processing right now, if any.")
    active_progress: float | None = Field(None, description="Progress (0.0–1.0) of the active generation.")
    active_stage: str | None = Field(None, description="Stage id of the active generation.")


class QueueInfo(_Response):
    counts: dict[str, int] | None = Field(None, description="Generation counts keyed by status (`queued`, `generating`, `done`, `error`).")
    active_generation_id: str | None = Field(None, description="Generation currently processing, if any.")
    active_progress: float | None = Field(None, description="Progress of the active generation.")
    active_stage: str | None = Field(None, description="Stage of the active generation.")


class SystemInfo(_Response):
    platform: str | None = Field(None, description="OS/platform string.")
    python: str | None = Field(None, description="Python version.")
    cpu_count: int | None = Field(None, description="Logical CPU count.")
    threads_configured: int | None = Field(None, description="PyTorch threads configured for the worker.")
    device_configured: str | None = Field(None, description="Configured inference device.")
    cpu_percent: float | None = Field(None, description="Instantaneous CPU utilisation percent.")
    ram_total_mb: float | None = Field(None, description="Total RAM in MB.")
    ram_used_mb: float | None = Field(None, description="Used RAM in MB.")
    ram_available_mb: float | None = Field(None, description="Available RAM in MB.")
    ram_percent: float | None = Field(None, description="RAM utilisation percent.")
    disk_free_gb: float | None = Field(None, description="Free disk on the data volume, GB.")
    disk_total_gb: float | None = Field(None, description="Total disk on the data volume, GB.")
    data_dir_mb: float | None = Field(None, description="Size of the studio data directory in MB.")
    models_dir: str | None = Field(None, description="Model weights directory.")


class WorkerInfo(_Response):
    loaded_model: str | None = Field(None, description="TTS model currently loaded in RAM (null when none, e.g. right after a transcription).")
    stt_loaded_model: str | None = Field(None, description="STT (faster-whisper) model currently loaded in RAM (null when none). Loading a TTS model unloads it and vice versa.")
    model_id: str | None = Field(None, description="Model id reported by load operations.")
    already_loaded: bool | None = Field(None, description="True when a load request found the model already in RAM.")
    load_ms: float | None = Field(None, description="Model load time in ms for load operations.")
    backend: str | None = Field(None, description="Active engine backend (`qwen3_tts`/`voxcpm`).")
    device: str | None = Field(None, description="Device the loaded model runs on.")
    dtype: str | None = Field(None, description="Tensor dtype (e.g. `float32`).")
    threads: int | None = Field(None, description="Worker thread count.")
    rss_mb: float | None = Field(None, description="Current worker resident memory in MB.")
    peak_rss_mb: float | None = Field(None, description="Peak worker resident memory in MB.")
    torch_version: str | None = Field(None, description="PyTorch version in the worker.")
    alive: bool | None = Field(None, description="Worker subprocess running (status responses).")
    pid: int | None = Field(None, description="Worker process id (status responses).")
    fake: bool | None = Field(None, description="True under the deterministic fake test engine.")
    warning: str | None = Field(None, description="Worker warning banner, when present.")


class SystemStatusResponse(_Response):
    system: SystemInfo | None = Field(None, description="Host machine metrics. Computing this scans the data directory — do not poll it aggressively; use `/api/health` for polling.")
    worker: WorkerInfo | None = Field(None, description="Inference worker state.")
    default_base_model: str | None = Field(None, description="App-wide default Base model id.")
    queue: QueueInfo | None = Field(None, description="Queue counts and the active job.")
    models: list[ModelInfo] | None = Field(None, description="Model registry with installed/available state.")


class LoadModelResponse(_Response):
    ok: bool = Field(description="Always `true` on success.")
    worker: WorkerInfo | None = Field(None, description="Worker state returned by the load/unload operation.")


class DefaultBaseModelResponse(_Response):
    ok: bool = Field(description="Always `true` on success.")
    default_base_model: str = Field(description="The Base model now used by new cloning jobs and new projects.")


class WorkerLogResponse(_Response):
    lines: list[str] = Field(description="Most recent worker log lines (stderr: model/library logs), oldest first.")
