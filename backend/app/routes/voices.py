"""Voice library endpoints: voice profiles and reference recordings."""
from __future__ import annotations

import asyncio
import shutil
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from ..api_docs import binary_responses, error_responses
from .. import db
from ..audio import AudioError, normalize_reference, safe_filename
from ..config import (
    ALLOWED_AUDIO_EXTENSIONS,
    DATA_DIR,
    MAX_REFERENCE_SECONDS,
    MAX_UPLOAD_BYTES,
    MIN_REFERENCE_SECONDS,
    SUPPORTED_LANGUAGES,
)
from ..schemas import (
    LANGUAGE_DESC,
    LANGUAGE_ENUM,
    DeleteResult,
    ReferenceId,
    VoiceId,
    VoiceReferenceResponse,
    VoiceResponse,
)
from ..serializers import serialize_reference, serialize_voice
from ..validation import parse_bool

router = APIRouter(prefix="/api", tags=["voices"])

_AUDIO_FORMATS_DESC = (
    "Audio file to normalise (extensions: "
    + ", ".join(sorted(ALLOWED_AUDIO_EXTENSIONS))
    + f"; max {MAX_UPLOAD_BYTES // (1024 * 1024)} MB). Decoded audio must be "
    f"{MIN_REFERENCE_SECONDS:g}–{MAX_REFERENCE_SECONDS:g} s (3–15 s of clean speech recommended) "
    "and is stored as mono 24 kHz PCM16 WAV."
)
_BOOL_FORM_DESC = "Boolean as text: `true`/`false` (also accepts `1`/`yes`/`on`)."


async def _save_upload(upload: UploadFile, dst: Path) -> int:
    dst.parent.mkdir(parents=True, exist_ok=True)
    size = 0
    with open(dst, "wb") as fh:
        while True:
            chunk = await upload.read(1024 * 1024)
            if not chunk:
                break
            size += len(chunk)
            if size > MAX_UPLOAD_BYTES:
                fh.close()
                dst.unlink(missing_ok=True)
                raise HTTPException(413, "Audio file is too large (max 100 MB)")
            fh.write(chunk)
    if size == 0:
        dst.unlink(missing_ok=True)
        raise HTTPException(400, "Uploaded file is empty")
    return size


async def process_reference(
    voice_id: str,
    upload: UploadFile,
    transcript: str = "",
    emotion_tag: str = "",
    delivery_tag: str = "",
    is_default: bool = False,
    x_vector_only: bool = False,
) -> dict:
    original_name = upload.filename or "reference.wav"
    ext = Path(original_name).suffix.lower()
    if ext not in ALLOWED_AUDIO_EXTENSIONS:
        raise HTTPException(400, f"Unsupported audio format '{ext}'. Allowed: {', '.join(sorted(ALLOWED_AUDIO_EXTENSIONS))}")
    ref_id = db.new_id()
    voice_dir = DATA_DIR / "voices" / voice_id
    original_path = voice_dir / "originals" / f"{ref_id}_{safe_filename(original_name, 'reference')}{ext}"
    wav_path = voice_dir / "refs" / f"{ref_id}.wav"
    try:
        await _save_upload(upload, original_path)
        duration, sr = await asyncio.to_thread(normalize_reference, original_path, wav_path)
    except HTTPException:
        original_path.unlink(missing_ok=True)
        wav_path.unlink(missing_ok=True)
        raise
    except AudioError as exc:
        original_path.unlink(missing_ok=True)
        wav_path.unlink(missing_ok=True)
        raise HTTPException(400, str(exc))
    except Exception as exc:
        original_path.unlink(missing_ok=True)
        wav_path.unlink(missing_ok=True)
        raise HTTPException(400, f"Could not process audio: {exc}")
    if duration < MIN_REFERENCE_SECONDS:
        original_path.unlink(missing_ok=True)
        wav_path.unlink(missing_ok=True)
        raise HTTPException(
            400,
            f"Reference recording is too short (minimum {MIN_REFERENCE_SECONDS:g} s; 3–15 s recommended).",
        )
    if duration > MAX_REFERENCE_SECONDS:
        original_path.unlink(missing_ok=True)
        wav_path.unlink(missing_ok=True)
        raise HTTPException(
            400,
            f"Reference recording is too long (maximum {MAX_REFERENCE_SECONDS:g} s; 3–15 s recommended).",
        )
    try:
        ref = db.create_reference(
            voice_id,
            {
                "original_filename": original_name,
                "original_path": str(original_path.resolve()),
                "wav_path": str(wav_path.resolve()),
                "duration_sec": round(duration, 3),
                "sample_rate": sr,
                "transcript": (transcript or "").strip(),
                "emotion_tag": (emotion_tag or "").strip(),
                "delivery_tag": (delivery_tag or "").strip(),
                "is_default": is_default,
                "x_vector_only": x_vector_only,
            },
        )
    except Exception:
        original_path.unlink(missing_ok=True)
        wav_path.unlink(missing_ok=True)
        raise
    return ref


@router.get(
    "/voices", response_model=list[VoiceResponse],
    summary="List voice profiles (with their references)",
)
def list_voices(
    q: str | None = Query(None, description="Case-insensitive substring search over `name`, `speaker_name` and `description`."),
) -> list[dict]:
    """All voice profiles, newest first, each with its reference recordings
    (default first) and `reference_count`."""
    voices = db.list_voices()
    if q:
        needle = q.lower()
        voices = [
            v for v in voices
            if needle in (v.get("name") or "").lower()
            or needle in (v.get("speaker_name") or "").lower()
            or needle in (v.get("description") or "").lower()
        ]
    return [serialize_voice(v) for v in voices]


@router.post(
    "/voices", status_code=201, response_model=VoiceResponse,
    responses=error_responses(400, 413),
    summary="Create a voice profile, optionally with a first reference",
)
async def create_voice(
    name: str = Form(..., description="Voice display name (required, non-empty, max 80 chars).", examples=["Ana"]),
    description: str = Form("", description="Free-form notes about the voice."),
    speaker_name: str = Form("", description="Speaker name used in prompts/exports; defaults to `name`."),
    language: str = Form("Spanish", description=LANGUAGE_DESC, json_schema_extra=LANGUAGE_ENUM),
    transcript: str = Form("", description="Exact spoken words in the uploaded `file`; improves cloning fidelity (ignored when `x_vector_only`)."),
    emotion_tag: str = Form("", description="Emotion preset/tag this recording was performed in (e.g. `fear`); used for Qwen Base variant selection."),
    delivery_tag: str = Form("", description="Delivery preset/tag this recording was performed in (e.g. `whisper`); used for Qwen Base variant selection."),
    is_default: str = Form("true", description=f"Mark the uploaded reference as the voice's default. {_BOOL_FORM_DESC}"),
    x_vector_only: str = Form("false", description=f"Speaker-embedding-only cloning (ignores transcript; lower fidelity). {_BOOL_FORM_DESC}"),
    file: UploadFile | None = File(None, description=_AUDIO_FORMATS_DESC + " Omit to create the profile first and add references later."),
):
    """Create a voice profile from multipart form data. When `file` is sent
    it becomes a reference recording in the same call (and the default one
    when `is_default` is true, which is the form default); if the audio fails
    validation the whole creation is rolled back. Recording extra takes with
    different `emotion_tag`/`delivery_tag` values is what lets Qwen Base
    cloning honour emotion/delivery requests."""
    name = name.strip()
    if not name:
        raise HTTPException(400, "Voice name is required")
    if len(name) > 80:
        raise HTTPException(400, "Voice name is too long (max 80 chars)")
    if language not in SUPPORTED_LANGUAGES:
        # Case-insensitive canonicalisation, mirroring JSON endpoints.
        canonical = next((l for l in SUPPORTED_LANGUAGES if l.lower() == language.strip().lower()), None)
        if canonical is None:
            raise HTTPException(400, f"Unsupported language. Supported: {', '.join(SUPPORTED_LANGUAGES)}")
        language = canonical
    voice = db.create_voice(name, description.strip(), speaker_name.strip() or name, language)
    try:
        if file is not None and (file.filename or ""):
            await process_reference(
                voice["id"], file, transcript, emotion_tag, delivery_tag,
                parse_bool(is_default, True), parse_bool(x_vector_only, False),
            )
    except Exception:
        shutil.rmtree(DATA_DIR / "voices" / voice["id"], ignore_errors=True)
        db.delete_voice(voice["id"])
        raise
    return serialize_voice(db.get_voice(voice["id"]))


@router.get(
    "/voices/{voice_id}", response_model=VoiceResponse,
    responses=error_responses(404),
    summary="Get one voice profile",
)
def get_voice(voice_id: VoiceId) -> dict:
    """One voice with all its reference recordings (default first)."""
    voice = db.get_voice(voice_id)
    if not voice:
        raise HTTPException(404, "Voice not found")
    return serialize_voice(voice)


class VoiceUpdate(BaseModel):
    name: str | None = Field(None, description="New display name (non-empty, max 80 chars when set).")
    description: str | None = Field(None, description="New free-form notes.")
    speaker_name: str | None = Field(None, description="New speaker name used in prompts/exports.")
    language: str | None = Field(None, description=LANGUAGE_DESC + " Case-insensitive; unknown values are rejected with 400.", json_schema_extra=LANGUAGE_ENUM)


@router.patch(
    "/voices/{voice_id}", response_model=VoiceResponse,
    responses=error_responses(400, 404),
    summary="Update voice profile fields",
)
def update_voice(voice_id: VoiceId, body: VoiceUpdate) -> dict:
    """Partial update: only fields present in the body are changed."""
    voice = db.get_voice(voice_id)
    if not voice:
        raise HTTPException(404, "Voice not found")
    fields = body.model_dump(exclude_unset=True)
    if "name" in fields and not (fields["name"] or "").strip():
        raise HTTPException(400, "Voice name cannot be empty")
    if "language" in fields and fields["language"] not in SUPPORTED_LANGUAGES:
        canonical = next(
            (l for l in SUPPORTED_LANGUAGES if l.lower() == (fields["language"] or "").strip().lower()), None,
        )
        if canonical is None:
            raise HTTPException(400, "Unsupported language")
        fields["language"] = canonical
    for key in ("name", "description", "speaker_name"):
        if key in fields and fields[key] is not None:
            fields[key] = fields[key].strip()
    voice = db.update_voice(voice_id, fields)
    return serialize_voice(voice)


@router.delete(
    "/voices/{voice_id}", response_model=DeleteResult,
    responses=error_responses(404),
    summary="Delete a voice and all its recordings",
)
def delete_voice(voice_id: VoiceId) -> dict:
    """Delete the profile and its whole on-disk voice directory (originals +
    normalised references). Dialogue characters that referenced this voice
    keep their slot but lose the voice binding."""
    voice = db.get_voice(voice_id)
    if not voice:
        raise HTTPException(404, "Voice not found")
    db.delete_voice(voice_id)
    shutil.rmtree(DATA_DIR / "voices" / voice_id, ignore_errors=True)
    return {"deleted": True, "id": voice_id}


@router.get(
    "/voices/{voice_id}/references", response_model=list[VoiceReferenceResponse],
    responses=error_responses(404),
    summary="List a voice's reference recordings",
)
def list_references(voice_id: VoiceId) -> list[dict]:
    """References of one voice, default first — the same objects nested in
    `GET /api/voices`, without the profile fields."""
    voice = db.get_voice(voice_id)
    if not voice:
        raise HTTPException(404, "Voice not found")
    return [serialize_reference(r, voice["name"]) for r in voice.get("references") or []]


@router.post(
    "/voices/{voice_id}/references", status_code=201, response_model=VoiceReferenceResponse,
    responses=error_responses(400, 404, 413),
    summary="Add a reference recording to a voice",
)
async def add_reference(
    voice_id: VoiceId,
    file: UploadFile = File(..., description=_AUDIO_FORMATS_DESC),
    transcript: str = Form("", description="Exact spoken words in `file`; improves cloning fidelity (ignored when `x_vector_only`)."),
    emotion_tag: str = Form("", description="Emotion preset/tag of this take (e.g. `fear`); Qwen Base selects it when that emotion is requested."),
    delivery_tag: str = Form("", description="Delivery preset/tag of this take (e.g. `whisper`); Qwen Base selects it when that delivery is requested."),
    is_default: str = Form("false", description=f"Make this the voice's default reference (clears the previous default). {_BOOL_FORM_DESC}"),
    x_vector_only: str = Form("false", description=f"Speaker-embedding-only cloning for this reference (ignores transcript). {_BOOL_FORM_DESC}"),
):
    """Upload an additional take for an existing voice (multipart). Tag
    takes with the emotion/delivery they were performed in to build the
    variant library Qwen Base clones select from."""
    voice = db.get_voice(voice_id)
    if not voice:
        raise HTTPException(404, "Voice not found")
    ref = await process_reference(
        voice_id, file, transcript, emotion_tag, delivery_tag,
        parse_bool(is_default, False), parse_bool(x_vector_only, False),
    )
    return serialize_reference(ref)


class ReferenceUpdate(BaseModel):
    transcript: str | None = Field(None, description="Exact spoken words of the recording.")
    emotion_tag: str | None = Field(None, description="Emotion preset/tag of this take (e.g. `fear`); '' clears the tag.")
    delivery_tag: str | None = Field(None, description="Delivery preset/tag of this take (e.g. `whisper`); '' clears the tag.")
    is_default: bool | None = Field(None, description="Make this the voice's default reference. Setting false is a no-op when it is the only default.")
    x_vector_only: bool | None = Field(None, description="Speaker-embedding-only mode for this reference (ignores transcript).")


@router.get(
    "/references/{ref_id}", response_model=VoiceReferenceResponse,
    responses=error_responses(404),
    summary="Get one reference recording",
)
def get_reference(ref_id: ReferenceId) -> dict:
    """Metadata for a single reference (including its owning `voice_name`),
    without fetching the whole voice."""
    ref = db.get_reference(ref_id)
    if not ref:
        raise HTTPException(404, "Reference not found")
    voice = db.get_voice(ref["voice_id"])
    return serialize_reference(ref, voice["name"] if voice else "")


@router.patch(
    "/references/{ref_id}", response_model=VoiceReferenceResponse,
    responses=error_responses(404),
    summary="Update a reference recording",
)
def update_reference(ref_id: ReferenceId, body: ReferenceUpdate) -> dict:
    """Partial update of transcript/tags/default flag. Retagging a take
    changes which cloned generations auto-select it (Qwen Base)."""
    fields = body.model_dump(exclude_unset=True)
    for key in ("transcript", "emotion_tag", "delivery_tag"):
        if key in fields and fields[key] is not None:
            fields[key] = fields[key].strip()
    ref = db.update_reference(ref_id, fields)
    if not ref:
        raise HTTPException(404, "Reference not found")
    return serialize_reference(ref)


@router.delete(
    "/references/{ref_id}", response_model=DeleteResult,
    responses=error_responses(404),
    summary="Delete a reference recording",
)
def delete_reference(ref_id: ReferenceId) -> dict:
    """Remove the recording and its files. If it was the default, the oldest
    remaining reference becomes the new default."""
    ref = db.delete_reference(ref_id)
    if not ref:
        raise HTTPException(404, "Reference not found")
    for key in ("wav_path", "original_path"):
        path = Path(ref.get(key) or "")
        if str(path) and path.is_file():
            try:
                path.unlink()
            except OSError:
                pass
    return {"deleted": True, "id": ref_id}


@router.get(
    "/references/{ref_id}/audio", response_class=FileResponse,
    responses=binary_responses("audio/wav"),
    summary="Stream a reference recording (normalised WAV)",
)
def reference_audio(
    ref_id: ReferenceId,
    download: bool = Query(False, description="true (or 1): send as a WAV attachment download; false: inline stream for playback."),
):
    """The normalised mono 24 kHz WAV used for cloning. Supports Range."""
    ref = db.get_reference(ref_id)
    if not ref:
        raise HTTPException(404, "Reference not found")
    path = Path(ref["wav_path"])
    if not path.is_file():
        raise HTTPException(404, "Reference audio file is missing on disk")
    voice = db.get_voice(ref["voice_id"])
    stem = safe_filename(f"{voice['name'] if voice else 'voice'}_{ref_id[:6]}", "reference")
    return FileResponse(
        str(path),
        media_type="audio/wav",
        filename=f"{stem}.wav" if download else None,
    )
