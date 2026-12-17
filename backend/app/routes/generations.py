"""Single-line generation, history and regeneration endpoints."""
from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .. import db
from ..config import DATA_DIR
from ..serializers import serialize_generation
from ..services import enqueue_generation
from ..validation import ValidationError

router = APIRouter(prefix="/api", tags=["generations"])


class GenerateRequest(BaseModel):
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


@router.post("/generations", status_code=201)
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


@router.get("/generations")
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


@router.get("/generations/{gen_id}")
def get_generation(gen_id: str) -> dict:
    gen = db.get_generation(gen_id)
    if not gen:
        raise HTTPException(404, "Generation not found")
    return serialize_generation(gen)


@router.get("/generations/{gen_id}/audio")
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


@router.post("/generations/{gen_id}/regenerate", status_code=201)
def regenerate(gen_id: str) -> dict:
    old = db.get_generation(gen_id)
    if not old:
        raise HTTPException(404, "Generation not found")
    if old.get("line_id"):
        line = db.get_line(old["line_id"])
        project = db.get_project(old["project_id"]) if old.get("project_id") else None
        if not line or not project:
            raise HTTPException(409, "The dialogue line or project for this generation no longer exists")
        if line.get("status") in ("queued", "generating"):
            raise HTTPException(409, "This line is already being generated")
        params = json.loads(old.get("params_json") or "{}")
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
                params=params,
                seed=old.get("seed"),
                kind="line",
                project_id=old.get("project_id"),
                line_id=old["line_id"],
            )
        except ValidationError as exc:
            raise HTTPException(400, str(exc))
        return serialize_generation(new_gen)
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
            kind=old.get("kind") or "single",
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
