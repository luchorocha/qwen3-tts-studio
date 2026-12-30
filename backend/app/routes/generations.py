"""Single-line generation, history and regeneration endpoints."""
from __future__ import annotations

import json
import time

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from ..api_docs import binary_responses, error_responses
from .. import db
from ..config import DATA_DIR
from ..schemas import (
    DELIVERY_DESC,
    EMOTION_DESC,
    LANGUAGE_DESC,
    LANGUAGE_ENUM,
    MODEL_ID_DESC,
    SEED_DESC,
    SPEAKER_DESC,
    SPEAKER_ENUM,
    DeleteResult,
    GenerationId,
    GenerationParams,
    GenerationResponse,
    HistoryResponse,
    params_as_dict,
)
from ..serializers import serialize_generation
from ..services import enqueue_generation
from ..validation import ValidationError

router = APIRouter(prefix="/api", tags=["generations"])

# Backwards-compatible names (response models now live in app.schemas).
Generation = GenerationResponse
History = HistoryResponse


class GenerateRequest(BaseModel):
    """Speech request. Choose a cloned voice *or* a preset speaker."""

    model_config = {"json_schema_extra": {"examples": [
        {"voice_id": "YOUR_VOICE_ID", "text": "Hola, ¿cómo estás?", "language": "Spanish"},
        {"preset_speaker": "Ryan", "text": "Hello!", "language": "English", "emotion": "happiness", "delivery": "fast"},
    ]}}

    voice_id: str | None = Field(
        None,
        description="Cloned voice profile ID from `GET /api/voices`. Required for cloning unless `preset_speaker` is set (preset wins if both are given).",
        examples=["9f1c0a2b3d4e5f60718293a4b5c6d7e8"],
    )
    reference_id: str | None = Field(
        None,
        description="Specific reference recording of `voice_id` to clone from. Omit to auto-select: a recording tagged with the requested `emotion`/`delivery` wins, otherwise the voice's default reference.",
    )
    preset_speaker: str | None = Field(
        None, description=SPEAKER_DESC, json_schema_extra=SPEAKER_ENUM, examples=["Ryan"],
    )
    model_id: str | None = Field(None, description=MODEL_ID_DESC)
    text: str = Field(
        ..., min_length=1,
        description="Text to synthesize (1–800 characters after trimming; split longer passages into multiple jobs/lines).",
        examples=["Hola, ¿cómo estás?"],
    )
    language: str = Field("Spanish", description=LANGUAGE_DESC, json_schema_extra=LANGUAGE_ENUM, examples=["Spanish"])
    emotion: str = Field("", description=EMOTION_DESC, examples=["calm"])
    delivery: str = Field("", description=DELIVERY_DESC, examples=["whisper"])
    params: GenerationParams = Field(
        default_factory=GenerationParams,
        description="Partial sampling parameters, merged over the defaults from `GET /api/options` (see `GenerationParams` for ranges). Unknown keys are rejected with 400. Ignored by VoxCPM2 (seed still applies).",
    )
    seed: int | None = Field(None, ge=0, le=2**31 - 1, description=SEED_DESC)


def _await_generation(gen_id: str, wait_seconds: float) -> dict | None:
    """Long-poll a generation until it finishes or the wait budget expires."""
    deadline = time.monotonic() + wait_seconds
    while True:
        gen = db.get_generation(gen_id)
        if gen is None or gen.get("status") in ("done", "error") or time.monotonic() >= deadline:
            return gen
        time.sleep(min(0.25, max(0.0, deadline - time.monotonic())))


@router.post(
    "/generations", status_code=201, response_model=GenerationResponse,
    responses=error_responses(400),
    summary="Queue a speech generation",
)
def create_generation(
    body: GenerateRequest,
    wait_seconds: float = Query(
        0, ge=0, le=600,
        description="Long-poll budget: wait up to this many seconds for the job to finish before responding (still HTTP 201). CPU generation takes ~6–14× real time, so scripts usually poll `GET /api/generations/{id}` instead; 0 returns as soon as the job is queued.",
    ),
) -> dict:
    """Queue one line of speech and return the job (status `queued`, or its
    final state when `wait_seconds` was used).

    Exactly one of `voice_id` (cloning with a Base model) or
    `preset_speaker` (CustomVoice 1.7B) selects the voice; `model_id`
    overrides the default engine for that mode. Jobs run one at a time in
    FIFO order (grouped per model when queued through projects), so poll
    with `GET /api/generations/{gen_id}` until `status` is `done`/`error`.
    """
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
            params=params_as_dict(body.params),
            seed=body.seed,
            kind="single",
        )
    except ValidationError as exc:
        raise HTTPException(400, str(exc))
    if wait_seconds > 0:
        gen = _await_generation(gen["id"], wait_seconds) or gen
    return serialize_generation(gen)


@router.get(
    "/generations", response_model=HistoryResponse,
    summary="List generation history (paginated, filterable)",
)
def list_generations(
    limit: int = Query(50, ge=1, le=200, description="Page size (1–200)."),
    offset: int = Query(0, ge=0, description="Number of matching jobs to skip."),
    kind: str | None = Query(None, description="Filter by take origin: `single` (Studio/History) or `line` (dialogue line).", json_schema_extra={"enum": ["single", "line"]}),
    status: str | None = Query(None, description="Filter by job status.", json_schema_extra={"enum": ["queued", "generating", "done", "error"]}),
    voice_id: str | None = Query(None, description="Only takes cloned from this voice profile."),
    project_id: str | None = Query(None, description="Only takes belonging to this dialogue project."),
    line_id: str | None = Query(None, description="Only takes for this dialogue line (all its history across regenerations)."),
    model_id: str | None = Query(None, description="Only takes produced by this model registry id."),
    q: str | None = Query(None, description="Case-insensitive substring search over the synthesized `text`."),
) -> dict:
    """History, newest first. `total` counts all matches (before paging), so
    clients can drive a pager with `limit`/`offset`."""
    rows, total = db.list_generations(limit, offset, kind, status, voice_id, project_id, line_id, model_id, q)
    voices = {v["id"]: v for v in db.list_voices()}
    return {"items": [serialize_generation(g, voices) for g in rows], "total": total}


@router.get(
    "/generations/{gen_id}", response_model=GenerationResponse,
    responses=error_responses(404),
    summary="Get one generation job (poll this)",
)
def get_generation(
    gen_id: GenerationId,
    wait_seconds: float = Query(
        0, ge=0, le=600,
        description="Long-poll: block up to this many seconds until the job reaches `done`/`error`, then return its final state. 0 (default) returns immediately.",
    ),
) -> dict:
    """Status, progress/stage, timings, `effective_instruction`, `error`,
    and (once `done`) the `audio_url`/`download_url` WAV links."""
    gen = db.get_generation(gen_id)
    if not gen:
        raise HTTPException(404, "Generation not found")
    if wait_seconds > 0 and gen.get("status") in ("queued", "generating"):
        gen = _await_generation(gen_id, wait_seconds) or gen
    return serialize_generation(gen)


@router.get("/generations/{gen_id}/audio", response_class=FileResponse, responses=binary_responses("audio/wav"), summary="Stream generated WAV (24 kHz mono, or 48 kHz for VoxCPM2)")
def generation_audio(
    gen_id: GenerationId,
    download: bool = Query(False, description="true (or 1): send as a WAV attachment download; false: inline stream for playback."),
):
    """404 until the job is `done` (check the job's `status` first). Supports
    HTTP Range requests, so `<audio>` seeking works."""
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


@router.post(
    "/generations/{gen_id}/regenerate", status_code=201, response_model=GenerationResponse,
    responses=error_responses(400, 404),
    summary="Regenerate a take as a new standalone job",
)
def regenerate(gen_id: GenerationId) -> dict:
    """Queue a fresh job with the same text/voice-or-speaker/model/direction/
    params/seed as an existing generation. The new job (new id) is returned;
    the old take is kept until deleted. Dialogue-line takes replay as
    standalone `single` jobs — to replace a line's audio in its project, use
    `POST /api/lines/{line_id}/generate` instead."""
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


@router.post(
    "/generations/{gen_id}/cancel", response_model=GenerationResponse,
    responses=error_responses(404, 409),
    summary="Cancel a queued generation",
)
def cancel_generation(gen_id: GenerationId) -> dict:
    """Cancel a job that is still `queued`: it ends as `status=error`,
    `stage=cancelled`, `error="Cancelled by user"`. If the job belongs to a
    dialogue line, the line is reset to `pending` so it can be generated
    again. A job the worker has already claimed (`generating`) cannot be
    cancelled — wait for it to finish, then delete it (409)."""
    try:
        gen = db.cancel_generation(gen_id)
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    if not gen:
        raise HTTPException(404, "Generation not found")
    return serialize_generation(gen)


@router.delete(
    "/generations/{gen_id}", response_model=DeleteResult,
    responses=error_responses(404, 409),
    summary="Delete a generation and its WAV",
)
def delete_generation(gen_id: GenerationId) -> dict:
    """Remove a finished/errored take and its audio file. Queued/generating
    jobs cannot be deleted (409) — cancel queued jobs first. Deleting a
    line's current take resets that line to `pending`; the project and other
    takes are kept."""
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
