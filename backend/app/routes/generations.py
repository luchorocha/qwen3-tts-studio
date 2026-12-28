"""Single-line generation, history and regeneration endpoints."""
from __future__ import annotations

import json
from typing import Literal
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from ..api_docs import binary_responses
from .. import db
from ..config import DATA_DIR
from ..serializers import serialize_generation
from ..services import enqueue_generation
from ..validation import ValidationError

router = APIRouter(prefix="/api", tags=["generations"])


class Generation(BaseModel, extra="allow"):
    id: str
    status: Literal["queued", "generating", "done", "error"]
    text: str
    model_id: str
    progress: float
    stage: str
    error: str | None
    audio_url: str | None
    download_url: str | None


class History(BaseModel):
    items: list[Generation]
    total: int


class GenerateRequest(BaseModel):
    """Use voice_id for cloning or preset_speaker for CustomVoice."""

    model_config = {"json_schema_extra": {"examples": [
        {"voice_id": "YOUR_VOICE_ID", "text": "Hola, ¿cómo estás?"},
        {"preset_speaker": "Ryan", "text": "Hello!", "language": "English"},
    ]}}

    voice_id: str | None = None
    reference_id: str | None = None
    preset_speaker: str | None = None
    model_id: str | None = None
    text: str = Field(..., min_length=1)
    language: str = "Spanish"
    emotion: str = ""
    delivery: str = ""
    params: dict = Field(default_factory=dict)
    seed: int | None = None


@router.post("/generations", status_code=201, response_model=Generation)
def create_generation(body: GenerateRequest) -> dict:
    try:
        gen = enqueue_generation(
            voice_id=body.voice_id,
            reference_id=body.reference_id,
            preset_speaker=body.preset_speaker,
            model_id=body.model_id,
            text=body.text,
            language=body.language,
            emotion=body.emotion,
            delivery=body.delivery,
            params=body.params,
            seed=body.seed,
            kind="single",
        )
    except ValidationError as exc:
        raise HTTPException(400, str(exc))
    return serialize_generation(gen)


@router.get("/generations", response_model=History)
def list_generations(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    kind: str | None = None,
    status: str | None = None,
    voice_id: str | None = None,
    project_id: str | None = None,
) -> dict:
    rows, total = db.list_generations(limit, offset, kind, status, voice_id, project_id)
    voices = {v["id"]: v for v in db.list_voices()}
    return {"items": [serialize_generation(g, voices) for g in rows], "total": total}


@router.get("/generations/{gen_id}", response_model=Generation)
def get_generation(gen_id: str) -> dict:
    gen = db.get_generation(gen_id)
    if not gen:
        raise HTTPException(404, "Generation not found")
    return serialize_generation(gen)


@router.get("/generations/{gen_id}/audio", response_class=FileResponse, responses=binary_responses("audio/wav"))
def generation_audio(gen_id: str, download: int = 0):
    gen = db.get_generation(gen_id)
    if not gen:
        raise HTTPException(404, "Generation not found")
    if not gen.get("audio_path"):
        raise HTTPException(404, "Generation has no audio yet")
    path = DATA_DIR / gen["audio_path"]
    if not path.is_file():
        raise HTTPException(404, "Audio file is missing on disk")
    return FileResponse(
        str(path),
        media_type="audio/wav",
        filename=f"qwen3-tts-{gen_id[:8]}.wav" if download else None,
    )


@router.post("/generations/{gen_id}/regenerate", status_code=201, response_model=Generation)
def regenerate(gen_id: str) -> dict:
    old = db.get_generation(gen_id)
    if not old:
        raise HTTPException(404, "Generation not found")
    try:
        new_gen = enqueue_generation(
            voice_id=old.get("voice_id"),
            reference_id=old.get("reference_id"),
            preset_speaker=old.get("preset_speaker") or None,
            model_id=old.get("model_id"),
            text=old["text"],
            language=old.get("language") or "Spanish",
            emotion=old.get("emotion") or "",
            delivery=old.get("delivery") or "",
            params=json.loads(old.get("params_json") or "{}"),
            seed=old.get("seed"),
            # History replays are standalone takes. Dialogue-line audio is
            # replaced through the dialogue editor, never by an orphaned line job.
            kind="single",
        )
    except ValidationError as exc:
        raise HTTPException(400, str(exc))
    return serialize_generation(new_gen)


@router.delete("/generations/{gen_id}")
def delete_generation(gen_id: str) -> dict:
    try:
        gen = db.delete_generation(gen_id)
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    if not gen:
        raise HTTPException(404, "Generation not found")
    if gen.get("audio_path"):
        try:
            (DATA_DIR / gen["audio_path"]).unlink(missing_ok=True)
        except OSError:
            pass
    return {"deleted": True, "id": gen_id}
