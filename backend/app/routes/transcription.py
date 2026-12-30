"""Speech-to-text endpoints: upload, stored references and generations.

Transcription runs in the isolated inference worker (faster-whisper,
CTranslate2 int8 on CPU) serialized with TTS jobs: the worker unloads any
TTS model before transcribing and reloads it on the next generation, so
only one heavy model family is in RAM at a time. Requests therefore wait
behind a currently running generation, but the worker's FIFO stdin
ordering keeps results correct.
"""
from __future__ import annotations

import asyncio
import os
import uuid
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile

from .. import db, runtime
from ..api_docs import error_responses
from ..audio import AudioError, decode_to_wav16k
from ..config import (
    DATA_DIR,
    DEFAULT_STT_MODEL,
    MAX_STT_DURATION_SEC,
    STT_MODEL_REGISTRY,
    stt_model_dir,
    stt_model_installed,
    stt_package_available,
)
from ..schemas import (
    GenerationId,
    ReferenceId,
    TranscriptionResponse,
)
from ..validation import ValidationError, canonical_stt_language, parse_bool
from .voices import _save_upload

router = APIRouter(prefix="/api", tags=["transcription"])

_MODEL_DESC = (
    "STT model registry id from `/api/options` (`stt_models`). Omit for the "
    "default (`faster-whisper-small`). Large-v3 is the most accurate for "
    "long recordings; Base is fastest for short reference clips."
)
_LANGUAGE_DESC = (
    "Language to transcribe: an app language name (`Spanish`, case-insensitive), "
    "a Whisper code (`es`), or empty/`auto` to auto-detect. Supported: es, en, zh, ja, ko, de, fr, it, pt, ru."
)
_WORDS_DESC = "Return DTW-aligned per-word timestamps (start/end/probability). Slightly slower; leave on for karaoke highlighting and precise subtitle timing."
_VAD_DESC = "Trim long silences with the built-in VAD before decoding (faster and avoids silence hallucinations; timestamps stay on the original timeline)."
_BEAM_DESC = "Whisper beam size (1 = greedy/fastest, 5 = default quality)."
_TRANSCRIPT_DESC = (
    "Known original transcript of the audio. When supplied (non-empty), the request switches to FORCED ALIGNMENT: "
    "Whisper still recognizes the audio for timing, but the returned text and per-word timestamps are those of YOUR "
    "words, sequence-aligned onto the recognized timings (unmatched words interpolated between neighbours). "
    "Use for karaoke/subtitle timing of a known script, or to timestamp a reference clip whose exact words you typed. "
    "Matching is case/accent/punctuation-insensitive, so recognition quirks do not leak into the output text."
)


def _fake_engine() -> bool:
    return os.environ.get("QWEN_TTS_FAKE_ENGINE", "0") == "1"


def _resolve_stt(model_id: str | None) -> str:
    model_id = (model_id or "").strip() or DEFAULT_STT_MODEL
    if model_id not in STT_MODEL_REGISTRY:
        raise HTTPException(
            400,
            f"Unknown STT model_id '{model_id}'. Available: {', '.join(STT_MODEL_REGISTRY)}",
        )
    if not stt_model_installed(model_id):
        raise HTTPException(
            400,
            f"STT model {model_id} is not installed (expected at {stt_model_dir(model_id)}). "
            f"Run: scripts/download_models.py --models {model_id}",
        )
    if not _fake_engine() and not stt_package_available(model_id):
        raise HTTPException(
            400,
            "The faster-whisper engine package is not installed in this Python environment. "
            "Run scripts/install.sh (omit --no-stt) and restart the app.",
        )
    return model_id


async def _run_transcription(
    *,
    src_path: Path,
    model_id_raw: str | None,
    language_raw: str | None,
    word_timestamps: bool,
    vad_filter: bool,
    beam_size: int,
    source_type: str,
    source_id: str | None,
    provided_text: str | None = None,
) -> dict:
    provided_text = (provided_text or "").strip() or None
    if runtime.worker is None:
        raise HTTPException(503, "Worker not available")
    model_id = _resolve_stt(model_id_raw)
    try:
        language = canonical_stt_language(language_raw)
    except ValidationError as exc:
        raise HTTPException(400, str(exc))

    tmp16 = DATA_DIR / "tmp" / f"stt-{uuid.uuid4().hex}.wav"
    try:
        duration, _sr = await asyncio.to_thread(decode_to_wav16k, src_path, tmp16)
        if duration > MAX_STT_DURATION_SEC:
            raise HTTPException(
                400,
                f"Audio is {duration:.0f} s; transcription is limited to {MAX_STT_DURATION_SEC} s per request. Split the recording and transcribe in pieces.",
            )
        try:
            data = await runtime.worker.request(
                "transcribe",
                {
                    "audio_path": str(tmp16),
                    "model_id": model_id,
                    "language": language,
                    "word_timestamps": word_timestamps,
                    "vad_filter": vad_filter,
                    "beam_size": beam_size,
                    "provided_text": provided_text,
                },
                inactivity_timeout=900,
            )
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(500, f"Transcription failed in worker: {exc}")
    except AudioError as exc:
        raise HTTPException(400, f"Could not decode audio: {exc}")
    finally:
        tmp16.unlink(missing_ok=True)

    segments = data.get("segments") or []
    words: list[dict] = []
    for seg in segments:
        words.extend(seg.get("words") or [])
    return {
        "text": data.get("text") or "",
        "alignment_mode": data.get("alignment_mode") or ("forced" if provided_text else "recognition"),
        "provided_text": data.get("provided_text") or provided_text,
        "language": data.get("language") or language or "unknown",
        "language_probability": data.get("language_probability"),
        "duration_sec": data.get("duration_sec"),
        "segments": segments,
        "words": words if word_timestamps else None,
        "model_id": data.get("model_id") or model_id,
        "load_ms": data.get("load_ms"),
        "transcribe_ms": data.get("transcribe_ms"),
        "peak_rss_mb": data.get("peak_rss_mb"),
        "source_type": source_type,
        "source_id": source_id,
        "applied_to_reference": False,
    }


@router.post(
    "/transcribe", response_model=TranscriptionResponse,
    responses=error_responses(400, 413, 500, 503),
    summary="Transcribe an uploaded audio file (words + timestamps)",
)
async def transcribe_upload(
    file: UploadFile = File(..., description="Audio file to transcribe (any format FFmpeg can decode; max 100 MB, max 3600 s). Decoded to 16 kHz mono for Whisper."),
    model_id: str | None = Form(None, description=_MODEL_DESC),
    language: str = Form("", description=_LANGUAGE_DESC),
    word_timestamps: str = Form("true", description=_WORDS_DESC + " Sent as form text: `true`/`false` (also `1`/`yes`/`on`)."),
    vad_filter: str = Form("true", description=_VAD_DESC + " Sent as form text: `true`/`false`."),
    beam_size: int = Form(5, ge=1, le=10, description=_BEAM_DESC),
    transcript: str = Form("", description=_TRANSCRIPT_DESC),
) -> dict:
    """Upload any audio file (recording, meeting, voice memo) and get the
    transcript with per-word start/end times. Runs in the shared inference
    worker serialized with TTS jobs — a running generation finishes first,
    and transcribing unloads the TTS model (it reloads on the next job).
    Returns segments plus a flattened `words` list; build SRT/VTT client-side
    from the segment or word times. Use `POST /api/references/{id}/transcribe`
    with `save=true` to file the result as a voice reference transcript."""
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in {".wav", ".mp3", ".m4a", ".flac", ".ogg", ".webm", ".aac", ".opus"}:
        suffix = ".bin"
    src_path = DATA_DIR / "tmp" / f"stt-src-{uuid.uuid4().hex}{suffix}"
    try:
        await _save_upload(file, src_path)
        return await _run_transcription(
            src_path=src_path,
            model_id_raw=model_id,
            language_raw=language,
            word_timestamps=parse_bool(word_timestamps, True),
            vad_filter=parse_bool(vad_filter, True),
            beam_size=beam_size,
            source_type="upload",
            source_id=None,
            provided_text=transcript or None,
        )
    finally:
        src_path.unlink(missing_ok=True)


@router.post(
    "/references/{ref_id}/transcribe", response_model=TranscriptionResponse,
    responses=error_responses(400, 404, 500, 503),
    summary="Transcribe a stored reference recording (optionally save as its transcript)",
)
async def transcribe_reference(
    ref_id: ReferenceId,
    model_id: str | None = Query(None, description=_MODEL_DESC),
    language: str = Query("", description=_LANGUAGE_DESC),
    word_timestamps: bool = Query(True, description=_WORDS_DESC),
    vad_filter: bool = Query(True, description=_VAD_DESC),
    beam_size: int = Query(5, ge=1, le=10, description=_BEAM_DESC),
    transcript: str = Query("", description=_TRANSCRIPT_DESC),
    align_to_saved_transcript: bool = Query(
        False,
        description="Force-align to the transcript already stored on this reference (ignored when `transcript` is given explicitly; 400 if the reference has no transcript yet).",
    ),
    save: bool = Query(False, description="Also store the transcript text as this reference's `transcript` (what cloning uses). Existing transcript is overwritten when true."),
) -> dict:
    """Transcribe the reference's normalized WAV (no re-upload needed).
    With `save=true` the recognized text replaces the reference transcript
    in one call — the fast path for building clone-ready voices instead of
    typing transcripts by hand. Review/edit afterwards via
    `PATCH /api/references/{ref_id}`; STT errors on names/numbers are common.

    Forced alignment: pass `transcript` (or `align_to_saved_transcript=true`
    to reuse the stored one) to get word timestamps for YOUR exact words —
    recognition only supplies the timing. `save=true` combined with an
    explicit `transcript` stores that same text as the reference transcript."""
    ref = db.get_reference(ref_id)
    if not ref:
        raise HTTPException(404, "Reference not found")
    src_path = Path(ref["wav_path"])
    if not src_path.is_file():
        raise HTTPException(404, "Reference audio file is missing on disk")
    provided_text = (transcript or "").strip() or None
    if provided_text is None and align_to_saved_transcript:
        provided_text = (ref.get("transcript") or "").strip() or None
        if provided_text is None:
            raise HTTPException(400, "Reference has no saved transcript to align to; pass `transcript` explicitly or transcribe with `save=true` first")
    result = await _run_transcription(
        src_path=src_path,
        model_id_raw=model_id,
        language_raw=language,
        word_timestamps=word_timestamps,
        vad_filter=vad_filter,
        beam_size=beam_size,
        source_type="reference",
        source_id=ref_id,
        provided_text=provided_text,
    )
    if save and result["text"]:
        db.update_reference(ref_id, {"transcript": result["text"]})
        result["applied_to_reference"] = True
    return result


@router.post(
    "/generations/{gen_id}/transcribe", response_model=TranscriptionResponse,
    responses=error_responses(400, 404, 500, 503),
    summary="Transcribe a generated take (verify what was spoken)",
)
async def transcribe_generation(
    gen_id: GenerationId,
    model_id: str | None = Query(None, description=_MODEL_DESC),
    language: str = Query("", description=_LANGUAGE_DESC),
    word_timestamps: bool = Query(True, description=_WORDS_DESC),
    vad_filter: bool = Query(True, description=_VAD_DESC),
    beam_size: int = Query(5, ge=1, le=10, description=_BEAM_DESC),
    transcript: str = Query("", description=_TRANSCRIPT_DESC),
    align_to_script: bool = Query(
        False,
        description="Force-align to the generation's requested `text` (ignored when `transcript` is given explicitly). Use to verify timing/QA a take against its script.",
    ),
) -> dict:
    """Transcribe a finished generation's WAV and compare it with the
    requested `text` — handy for QA of clones/pronunciation. 404 while the
    job has no audio yet (poll `GET /api/generations/{gen_id}` first).

    With `align_to_script=true` (or an explicit `transcript`), the returned
    word timestamps belong to the script words rather than the ASR guess —
    so mismatches surface as alignment stretches, and deletions in the take
    are interpolated between neighbouring words."""
    gen = db.get_generation(gen_id)
    if not gen:
        raise HTTPException(404, "Generation not found")
    if not gen.get("audio_path"):
        raise HTTPException(404, "Generation has no audio yet")
    src_path = DATA_DIR / gen["audio_path"]
    if not src_path.is_file():
        raise HTTPException(404, "Audio file is missing on disk")
    provided_text = (transcript or "").strip() or None
    if provided_text is None and align_to_script:
        provided_text = (gen.get("text") or "").strip() or None
    return await _run_transcription(
        src_path=src_path,
        model_id_raw=model_id,
        language_raw=language,
        word_timestamps=word_timestamps,
        vad_filter=vad_filter,
        beam_size=beam_size,
        source_type="generation",
        source_id=gen_id,
        provided_text=provided_text,
    )
