"""Voice library endpoints: voice profiles and reference recordings."""
from __future__ import annotations

import asyncio
import shutil
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from ..api_docs import binary_responses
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
from ..serializers import serialize_reference, serialize_voice
from ..validation import ValidationError, parse_bool

router = APIRouter(prefix="/api", tags=["voices"])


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


@router.get("/voices")
def list_voices() -> list[dict]:
    return [serialize_voice(v) for v in db.list_voices()]


@router.post("/voices", status_code=201)
async def create_voice(
    name: str = Form(...),
    description: str = Form(""),
    speaker_name: str = Form(""),
    language: str = Form("Spanish"),
    transcript: str = Form(""),
    emotion_tag: str = Form(""),
    delivery_tag: str = Form(""),
    is_default: str = Form("true"),
    x_vector_only: str = Form("false"),
    file: UploadFile | None = File(None),
):
    name = name.strip()
    if not name:
        raise HTTPException(400, "Voice name is required")
    if len(name) > 80:
        raise HTTPException(400, "Voice name is too long (max 80 chars)")
    if language not in SUPPORTED_LANGUAGES:
        raise HTTPException(400, f"Unsupported language. Supported: {', '.join(SUPPORTED_LANGUAGES)}")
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


@router.get("/voices/{voice_id}")
def get_voice(voice_id: str) -> dict:
    voice = db.get_voice(voice_id)
    if not voice:
        raise HTTPException(404, "Voice not found")
    return serialize_voice(voice)


class VoiceUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    speaker_name: str | None = None
    language: str | None = None


@router.patch("/voices/{voice_id}")
def update_voice(voice_id: str, body: VoiceUpdate) -> dict:
    if not db.get_voice(voice_id):
        raise HTTPException(404, "Voice not found")
    fields = body.model_dump(exclude_unset=True)
    if "name" in fields and not (fields["name"] or "").strip():
        raise HTTPException(400, "Voice name cannot be empty")
    if "language" in fields and fields["language"] not in SUPPORTED_LANGUAGES:
        raise HTTPException(400, "Unsupported language")
    for key in ("name", "description", "speaker_name"):
        if key in fields and fields[key] is not None:
            fields[key] = fields[key].strip()
    voice = db.update_voice(voice_id, fields)
    return serialize_voice(voice)


@router.delete("/voices/{voice_id}")
def delete_voice(voice_id: str) -> dict:
    voice = db.get_voice(voice_id)
    if not voice:
        raise HTTPException(404, "Voice not found")
    db.delete_voice(voice_id)
    shutil.rmtree(DATA_DIR / "voices" / voice_id, ignore_errors=True)
    return {"deleted": True, "id": voice_id}


@router.post("/voices/{voice_id}/references", status_code=201)
async def add_reference(
    voice_id: str,
    file: UploadFile = File(...),
    transcript: str = Form(""),
    emotion_tag: str = Form(""),
    delivery_tag: str = Form(""),
    is_default: str = Form("false"),
    x_vector_only: str = Form("false"),
):
    voice = db.get_voice(voice_id)
    if not voice:
        raise HTTPException(404, "Voice not found")
    ref = await process_reference(
        voice_id, file, transcript, emotion_tag, delivery_tag,
        parse_bool(is_default, False), parse_bool(x_vector_only, False),
    )
    return serialize_reference(ref)


class ReferenceUpdate(BaseModel):
    transcript: str | None = None
    emotion_tag: str | None = None
    delivery_tag: str | None = None
    is_default: bool | None = None
    x_vector_only: bool | None = None


@router.patch("/references/{ref_id}")
def update_reference(ref_id: str, body: ReferenceUpdate) -> dict:
    fields = body.model_dump(exclude_unset=True)
    for key in ("transcript", "emotion_tag", "delivery_tag"):
        if key in fields and fields[key] is not None:
            fields[key] = fields[key].strip()
    ref = db.update_reference(ref_id, fields)
    if not ref:
        raise HTTPException(404, "Reference not found")
    return serialize_reference(ref)


@router.delete("/references/{ref_id}")
def delete_reference(ref_id: str) -> dict:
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


@router.get("/references/{ref_id}/audio", response_class=FileResponse, responses=binary_responses("audio/wav"))
def reference_audio(ref_id: str, download: int = 0):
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
