"""Dialogue projects, characters, lines, generation, combine and export."""
from __future__ import annotations

import json
import shutil

from fastapi import APIRouter, HTTPException, Query

from pydantic import BaseModel, Field
from fastapi.responses import FileResponse

from ..api_docs import binary_responses, error_responses
from .. import db, runtime
from ..audio import AudioError, build_export_zip, concat_with_silence, safe_filename, wav_duration
from ..config import CUSTOM_VOICE_MODEL, DATA_DIR, MODEL_REGISTRY, model_installed
from ..schemas import (
    ALL_MODEL_IDS,
    DELIVERY_DESC,
    EMOTION_DESC,
    LANGUAGE_DESC,
    LANGUAGE_ENUM,
    SPEAKER_DESC,
    SPEAKER_ENUM,
    CharacterId,
    CharacterResponse,
    DeleteResult,
    ExportId,
    GenerationParams,
    GenerationResponse,
    LineId,
    LineResponse,
    ProjectDetailResponse,
    ProjectExportResponse,
    ProjectGenerateResponse,
    ProjectId,
    ProjectSummaryResponse,
    params_as_dict,
)
from ..settings import get_default_base_model
from ..serializers import (
    serialize_character,
    serialize_export,
    serialize_generation,
    serialize_line,
    serialize_project,
)
from ..services import enqueue_generation, enqueue_line, ensure_installed
from ..validation import (
    ValidationError,
    canonical_language,
    canonical_speaker,
    parse_bool,
    validate_params,
    validate_seed,
    validate_text,
)

router = APIRouter(prefix="/api", tags=["projects"])


def _project_or_404(project_id: str) -> dict:
    project = db.get_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")
    return project


def _clean_params_with_seed(params: dict | None) -> dict:
    params = params or {}
    seed = params.get("seed")
    cleaned = validate_params(params)
    if seed is not None and seed != "":
        cleaned["seed"] = validate_seed(seed)
    return cleaned


class ProjectCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=120, description="Project title (1–120 chars, non-empty after trimming).", examples=["First scene"])
    description: str = Field("", description="Free-form project notes.")
    base_model_id: str | None = Field(
        None,
        description="Base cloning model for cloned characters in this project. Omit for the app-wide default (`GET /api/options`). CustomVoice characters ignore it (they always use the CustomVoice model).",
        json_schema_extra={"enum": ALL_MODEL_IDS},
    )
    silence_sec: float = Field(0.6, ge=0, le=10, description="Default silence inserted between lines when combining (0–10 seconds).")


class ProjectUpdate(BaseModel):
    title: str | None = Field(None, description="New title (non-empty when set).")
    description: str | None = Field(None, description="New free-form notes.")
    base_model_id: str | None = Field(None, description="New Base cloning model for cloned characters.", json_schema_extra={"enum": ALL_MODEL_IDS})
    silence_sec: float | None = Field(None, ge=0, le=10, description="Default inter-line silence when combining (0–10 seconds).")


@router.get(
    "/projects", response_model=list[ProjectSummaryResponse],
    summary="List dialogue projects (summaries)",
)
def list_projects(
    q: str | None = Query(None, description="Case-insensitive substring search over `title` and `description`."),
    limit: int | None = Query(None, ge=1, le=200, description="Max projects to return. Omit for all."),
    offset: int = Query(0, ge=0, description="Number of matching projects to skip (with `limit`)."),
) -> list[dict]:
    """Project summaries (counts included, no characters/lines), most
    recently updated first. Use `GET /api/projects/{project_id}` for full
    detail."""
    projects = db.list_projects()
    if q:
        needle = q.lower()
        projects = [
            p for p in projects
            if needle in (p.get("title") or "").lower() or needle in (p.get("description") or "").lower()
        ]
    if offset:
        projects = projects[offset:]
    if limit is not None:
        projects = projects[:limit]
    return projects


@router.post(
    "/projects", status_code=201, response_model=ProjectDetailResponse,
    responses=error_responses(400),
    summary="Create a dialogue project",
)
def create_project(body: ProjectCreate) -> dict:
    """Create an empty project (add characters and lines next). The response
    is the full detail shape with empty cast/lines/exports."""
    title = body.title.strip()
    title = body.title.strip()
    if not title:
        raise HTTPException(400, "Project title is required")
    base_model = body.base_model_id or get_default_base_model()
    meta = MODEL_REGISTRY.get(base_model)
    if not meta or meta["kind"] != "base":
        base_ids = ", ".join(k for k, v in MODEL_REGISTRY.items() if v["kind"] == "base")
        raise HTTPException(400, f"base_model_id must be a Base cloning model ({base_ids})")
    if not (0 <= body.silence_sec <= 10):
        raise HTTPException(400, "silence_sec must be between 0 and 10")
    return serialize_project(db.create_project(title, body.description.strip(), base_model, body.silence_sec))


@router.get(
    "/projects/{project_id}", response_model=ProjectDetailResponse,
    responses=error_responses(404),
    summary="Get a project with characters, lines and exports",
)
def get_project(project_id: ProjectId) -> dict:
    """Full project detail: cast, ordered lines (each with its current take,
    progress and audio links), and past exports. This is the polling target
    while dialogue lines generate."""
    return serialize_project(_project_or_404(project_id))


@router.patch(
    "/projects/{project_id}", response_model=ProjectDetailResponse,
    responses=error_responses(400, 404),
    summary="Update project title, model or silence",
)
def update_project(project_id: ProjectId, body: ProjectUpdate) -> dict:
    """Partial update of title/description/base model/silence. Changing
    `base_model_id` affects future cloned-character generations in this
    project; existing takes are kept."""
    _project_or_404(project_id)
    fields = body.model_dump(exclude_unset=True)
    if "title" in fields:
        if not (fields["title"] or "").strip():
            raise HTTPException(400, "Project title cannot be empty")
        fields["title"] = fields["title"].strip()
    if "description" in fields:
        fields["description"] = (fields["description"] or "").strip()
    if "base_model_id" in fields:
        meta = MODEL_REGISTRY.get(fields["base_model_id"] or "")
        if not meta or meta["kind"] != "base":
            raise HTTPException(400, "base_model_id must be a Base model")
    if "silence_sec" in fields:
        if not (0 <= fields["silence_sec"] <= 10):
            raise HTTPException(400, "silence_sec must be between 0 and 10")
    return serialize_project(db.update_project(project_id, fields))


@router.delete(
    "/projects/{project_id}", response_model=DeleteResult,
    responses=error_responses(404),
    summary="Delete a project and its exports",
)
def delete_project(project_id: ProjectId) -> dict:
    """Delete the project, its characters/lines and export files. Past
    generations are kept in history with their project link cleared."""
    project = _project_or_404(project_id)
    for exp in project.get("exports", []):
        exp_dir = DATA_DIR / "exports" / exp["id"]
        shutil.rmtree(exp_dir, ignore_errors=True)
    db.delete_project(project_id)
    return {"deleted": True, "id": project_id}


# ------------------------------------------------------------------ characters
class CharacterCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=80, description="Character display name (1–80 chars).", examples=["Ana"])
    voice_id: str | None = Field(None, description="Cloned voice profile backing this character. Mutually exclusive with `preset_speaker`: exactly one should be set (voice wins if both are given).")
    preset_speaker: str | None = Field(None, description=SPEAKER_DESC, json_schema_extra=SPEAKER_ENUM, examples=["Ryan"])
    color: str = Field("#6366f1", description="UI accent colour (hex).")


class CharacterUpdate(BaseModel):
    name: str | None = Field(None, description="New display name (non-empty when set).")
    voice_id: str | None = Field(None, description="Rebind to a cloned voice profile (clears the preset speaker). Changing the binding resets the character's lines to `pending`.")
    preset_speaker: str | None = Field(None, description="Rebind to a CustomVoice preset speaker (clears the cloned voice).", json_schema_extra=SPEAKER_ENUM)
    color: str | None = Field(None, description="New UI accent colour (hex).")


def _validate_character_fields(fields: dict) -> dict:
    out = dict(fields)
    if "name" in out:
        if not (out["name"] or "").strip():
            raise HTTPException(400, "Character name cannot be empty")
        out["name"] = out["name"].strip()
    if out.get("voice_id"):
        voice = db.get_voice(out["voice_id"])
        if not voice:
            raise HTTPException(400, "Selected voice profile does not exist")
        out["preset_speaker"] = ""
    elif out.get("preset_speaker"):
        try:
            out["preset_speaker"] = canonical_speaker(out["preset_speaker"])
        except ValidationError as exc:
            raise HTTPException(400, str(exc))
        out["voice_id"] = None
    return out


@router.get(
    "/projects/{project_id}/characters", response_model=list[CharacterResponse],
    responses=error_responses(404),
    summary="List a project's characters",
)
def list_characters(project_id: ProjectId) -> list[dict]:
    """The project's cast in creation order (same objects as nested in the
    project detail)."""
    project = _project_or_404(project_id)
    return [serialize_character(c) for c in project.get("characters", [])]


@router.post(
    "/projects/{project_id}/characters", status_code=201, response_model=CharacterResponse,
    responses=error_responses(400, 404),
    summary="Add a character (cloned voice or preset speaker)",
)
def create_character(project_id: ProjectId, body: CharacterCreate) -> dict:
    """Bind a character to exactly one voice source: a cloned `voice_id`
    (uses the project's Base model) or a `preset_speaker` (CustomVoice).
    Both kinds can be mixed in one project."""
    _project_or_404(project_id)
    fields = _validate_character_fields(body.model_dump())
    return db.create_character(
        project_id, fields["name"], fields.get("voice_id"), fields.get("preset_speaker") or "", body.color or "#6366f1"
    )


@router.get(
    "/characters/{char_id}", response_model=CharacterResponse,
    responses=error_responses(404),
    summary="Get one character",
)
def get_character(char_id: CharacterId) -> dict:
    """One character by id, without fetching its whole project."""
    char = db.get_character(char_id)
    if not char:
        raise HTTPException(404, "Character not found")
    return serialize_character(char)


@router.patch(
    "/characters/{char_id}", response_model=CharacterResponse,
    responses=error_responses(400, 404),
    summary="Update a character (rename/rebind voice)",
)
def update_character(char_id: CharacterId, body: CharacterUpdate) -> dict:
    """Partial update. Rebinding `voice_id`/`preset_speaker` (to a different
    value) invalidates the character's recorded lines — they reset to
    `pending` without audio and can be regenerated; renaming or recolouring
    alone keeps existing takes."""
    if not db.get_character(char_id):
        raise HTTPException(404, "Character not found")
    fields = _validate_character_fields(body.model_dump(exclude_unset=True))
    return db.update_character(char_id, fields)


@router.delete(
    "/characters/{char_id}", response_model=DeleteResult,
    responses=error_responses(404),
    summary="Delete a character",
)
def delete_character(char_id: CharacterId) -> dict:
    """Remove the character. Its lines remain but become unassigned and must
    be given a character (or be deleted) before they can generate."""
    if not db.delete_character(char_id):
        raise HTTPException(404, "Character not found")
    return {"deleted": True, "id": char_id}


# ----------------------------------------------------------------------- lines
class LineCreate(BaseModel):
    character_id: str | None = Field(None, description="Character who speaks this line (must belong to the project). May be omitted while drafting; required before generation.")
    text: str = Field("", description="Line text. May be empty while drafting; max 800 chars. Required (non-empty) before generation.", examples=["¿Dónde estabas?"])
    language: str = Field("Spanish", description=LANGUAGE_DESC, json_schema_extra=LANGUAGE_ENUM)
    emotion: str = Field("", description=EMOTION_DESC)
    delivery: str = Field("", description=DELIVERY_DESC)
    params: GenerationParams = Field(
        default_factory=GenerationParams,
        description="Partial per-line sampling parameters (merged over defaults). May embed a `seed`, which then applies to this line.",
    )


class LineUpdate(BaseModel):
    character_id: str | None = Field(None, description="Reassign the speaking character (must belong to the same project).")
    text: str | None = Field(None, description="New line text (max 800 chars). Editing clears the current take.")
    language: str | None = Field(None, description=LANGUAGE_DESC, json_schema_extra=LANGUAGE_ENUM)
    emotion: str | None = Field(None, description=EMOTION_DESC + " Editing clears the current take.")
    delivery: str | None = Field(None, description=DELIVERY_DESC + " Editing clears the current take.")
    params: GenerationParams | None = Field(
        None,
        description="Replacement per-line sampling parameters (merged over defaults; may embed `seed`). Editing clears the current take.",
    )


class ReorderBody(BaseModel):
    line_ids: list[str] = Field(
        ...,
        description="Exactly the project's current line IDs, in the new spoken order (same set, no duplicates, none missing).",
        examples=[["line_id_1", "line_id_2"]],
    )


def _check_character_project(project_id: str, char_id: str | None) -> None:
    if not char_id:
        return
    char = db.get_character(char_id)
    if not char or char["project_id"] != project_id:
        raise HTTPException(400, "Character does not belong to this project")


@router.get(
    "/projects/{project_id}/lines", response_model=list[LineResponse],
    responses=error_responses(404),
    summary="List a project's lines in spoken order",
)
def list_project_lines(project_id: ProjectId) -> list[dict]:
    """All lines in spoken order, each with its current take — the same
    objects nested in the project detail, without cast/exports."""
    project = _project_or_404(project_id)
    return [serialize_line(line) for line in project.get("lines", [])]


@router.post(
    "/projects/{project_id}/lines", status_code=201, response_model=LineResponse,
    responses=error_responses(400, 404),
    summary="Append a line to a project",
)
def create_line(project_id: ProjectId, body: LineCreate) -> dict:
    """Append a line at the end of the dialogue (status `pending`). Empty
    text / missing character are allowed while drafting this endpoint, but
    generation and combine require both."""
    _project_or_404(project_id)
    _check_character_project(project_id, body.character_id)
    try:
        text = validate_text(body.text, allow_empty=True)
        language = canonical_language(body.language)
        params = _clean_params_with_seed(params_as_dict(body.params))
    except ValidationError as exc:
        raise HTTPException(400, str(exc))
    line = db.create_line(
        project_id, body.character_id, text, language, body.emotion.strip(), body.delivery.strip(), params
    )
    ser = serialize_project(_project_or_404(project_id))
    return next(l for l in ser["lines"] if l["id"] == line["id"])


@router.get(
    "/lines/{line_id}", response_model=LineResponse,
    responses=error_responses(404),
    summary="Get one dialogue line (with its current take)",
)
def get_line(line_id: LineId) -> dict:
    """One dialogue line with its params and current take (status, progress,
    audio links), without fetching the whole project."""
    line = db.get_line(line_id)
    if not line:
        raise HTTPException(404, "Line not found")
    return serialize_line(line)


@router.patch(
    "/lines/{line_id}", response_model=LineResponse,
    responses=error_responses(400, 404, 409),
    summary="Edit a line (text, speaker, direction, params)",
)
def update_line(line_id: LineId, body: LineUpdate) -> dict:
    """Partial edit. Changing text/language/emotion/delivery/params or the
    character clears the line's current audio (back to `pending`, no
    `current_generation`) — old takes stay in history. Editing a line that
    is queued/generating is a 409."""
    line = db.get_line(line_id)
    if not line:
        raise HTTPException(404, "Line not found")
    fields = body.model_dump(exclude_unset=True)
    clear_audio = False
    if "character_id" in fields:
        _check_character_project(line["project_id"], fields["character_id"])
        clear_audio = True
    if "text" in fields:
        try:
            fields["text"] = validate_text(fields["text"], allow_empty=True)
        except ValidationError as exc:
            raise HTTPException(400, str(exc))
        clear_audio = True
    if "language" in fields:
        try:
            fields["language"] = canonical_language(fields["language"])
        except ValidationError as exc:
            raise HTTPException(400, str(exc))
        clear_audio = True
    if "emotion" in fields:
        fields["emotion"] = (fields["emotion"] or "").strip()
        clear_audio = True
    if "delivery" in fields:
        fields["delivery"] = (fields["delivery"] or "").strip()
        clear_audio = True
    if "params" in fields:
        try:
            fields["params_json"] = json.dumps(_clean_params_with_seed(params_as_dict(fields.pop("params"))), ensure_ascii=False)
        except ValidationError as exc:
            raise HTTPException(400, str(exc))
        clear_audio = True
    if line.get("status") in ("queued", "generating") and clear_audio:
        raise HTTPException(409, "Cannot edit a line while it is being generated")
    updated = db.update_line(line_id, fields, clear_audio=clear_audio)
    project = db.get_project(line["project_id"])
    assert project is not None
    ser = serialize_project(project)
    return next(l for l in ser["lines"] if l["id"] == line_id)


@router.delete(
    "/lines/{line_id}", response_model=DeleteResult,
    responses=error_responses(404),
    summary="Delete a dialogue line",
)
def delete_line(line_id: LineId) -> dict:
    """Remove the line; remaining lines are re-positioned contiguously.
    Its generations stay in history (project link cleared for the line)."""
    if not db.get_line(line_id):
        raise HTTPException(404, "Line not found")
    db.delete_line(line_id)
    return {"deleted": True, "id": line_id}


@router.post(
    "/projects/{project_id}/lines/reorder", response_model=ProjectDetailResponse,
    responses=error_responses(400, 404),
    summary="Reorder a project's lines",
)
def reorder_lines(project_id: ProjectId, body: ReorderBody) -> dict:
    """Set the spoken order. `line_ids` must contain exactly the project's
    line ids (400 otherwise). Returns the updated project detail."""
    _project_or_404(project_id)
    try:
        db.reorder_lines(project_id, body.line_ids)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return serialize_project(_project_or_404(project_id))


# ------------------------------------------------------------------ generation
class ProjectGenerateBody(BaseModel):
    line_ids: list[str] | None = Field(
        None,
        description="Subset of the project's lines to generate, in the given order. Omit to target all lines.",
    )
    only_missing: bool = Field(
        True,
        description="When true (default), skip lines that already have a finished current take. When false, regenerate every targeted line.",
    )


class CombineBody(BaseModel):
    silence_sec: float | None = Field(
        None, ge=0, le=10,
        description="Silence between lines in the combined WAV (0–10 s). Omit to use the project's configured `silence_sec`.",
    )


def _prevalidate_line(project: dict, line: dict) -> None:
    if line.get("status") in ("queued", "generating"):
        return
    if not (line.get("text") or "").strip():
        raise HTTPException(400, f"Line {line['position'] + 1} has no text")
    char = db.get_character(line["character_id"]) if line.get("character_id") else None
    if not char or char["project_id"] != project["id"]:
        raise HTTPException(400, f"Line {line['position'] + 1} has no valid character assigned")
    if char.get("voice_id"):
        voice = db.get_voice(char["voice_id"])
        if not voice:
            raise HTTPException(400, f"Line {line['position'] + 1}: character voice profile no longer exists")
        if not (voice.get("references") or []):
            raise HTTPException(400, f"Line {line['position'] + 1}: voice '{voice['name']}' has no reference recording")
        model = project.get("base_model_id") or get_default_base_model()
        if not model_installed(model):
            raise HTTPException(400, f"Model {model} is not installed. Run: scripts/download_models.py --models {model}")
    elif char.get("preset_speaker"):
        if not model_installed(CUSTOM_VOICE_MODEL):
            raise HTTPException(400, f"Model {CUSTOM_VOICE_MODEL} is not installed. Run: scripts/download_models.py --models {CUSTOM_VOICE_MODEL}")
    else:
        raise HTTPException(400, f"Line {line['position'] + 1}: character '{char['name']}' has no voice or preset speaker assigned")


@router.post(
    "/lines/{line_id}/generate", status_code=201, response_model=GenerationResponse,
    responses=error_responses(400, 404, 409),
    summary="Generate (or regenerate) one line's audio",
)
def generate_line(line_id: LineId) -> dict:
    """Queue a new take for the line using its character's voice (project
    Base model + tag-matched/default reference) or preset speaker, with the
    line's own language/emotion/delivery/params/seed. 400 when the line has
    no text/character/voice or the required model is not installed; 409
    when the line is already queued/generating. The new job becomes the
    line's `current_generation` once accepted."""
    line = db.get_line(line_id)
    if not line:
        raise HTTPException(404, "Line not found")
    project = _project_or_404(line["project_id"])
    if line.get("status") in ("queued", "generating"):
        raise HTTPException(409, "Line is already queued or generating")
    _prevalidate_line(project, line)
    try:
        gen = enqueue_line(project, line)
    except db.LineConflict as exc:
        raise HTTPException(409, str(exc))
    except ValidationError as exc:
        raise HTTPException(400, str(exc))
    return serialize_generation(gen)


@router.post(
    "/projects/{project_id}/generate", status_code=201, response_model=ProjectGenerateResponse,
    responses=error_responses(400, 404),
    summary="Generate many lines (batch queue)",
)
def generate_project(project_id: ProjectId, body: ProjectGenerateBody) -> dict:
    """Queue takes for the targeted lines (all lines, or `line_ids` when
    given), honouring `only_missing`. Lines already queued/generating are
    reported in `skipped` instead of failing the batch. All targeted lines
    are pre-validated first (text, character, voice, installed model), so a
    400 here means nothing was queued. Poll the project detail for
    per-line progress."""
    project = _project_or_404(project_id)
    all_lines = project["lines"]
    if body.line_ids:
        by_id = {l["id"]: l for l in all_lines}
        fields_ids = []
        for lid in body.line_ids:
            if lid not in by_id:
                raise HTTPException(400, "A requested line does not belong to this project")
            fields_ids.append(lid)
        targets = [by_id[lid] for lid in fields_ids]
    else:
        targets = list(all_lines)
    if body.only_missing:
        targets = [
            l for l in targets
            if l.get("status") not in ("done", "queued", "generating") or not l.get("current_generation_id")
        ]
    skipped = [l["id"] for l in targets if l.get("status") in ("queued", "generating")]
    targets = [l for l in targets if l.get("status") not in ("queued", "generating")]
    if not targets:
        return {"generations": [], "skipped": skipped}
    for line in targets:
        _prevalidate_line(project, line)
    created = []
    for line in targets:
        try:
            gen = enqueue_line(project, line)
            created.append(serialize_generation(gen))
        except db.LineConflict:
            skipped.append(line["id"])
        except ValidationError as exc:
            raise HTTPException(400, f"Line {line['position'] + 1}: {exc}")
    return {"generations": created, "skipped": skipped}


# --------------------------------------------------------------------- combine
@router.post(
    "/projects/{project_id}/combine", status_code=201, response_model=ProjectExportResponse,
    responses=error_responses(400, 404),
    summary="Combine all lines into dialogue.wav + ZIP export",
)
def combine_project(project_id: ProjectId, body: CombineBody) -> dict:
    """Render the finished dialogue: every line must have a `done` current
    take (400 lists the missing line numbers otherwise). Creates an export
    whose combined WAV (24 kHz mono, `silence_sec` between lines) streams
    from `audio_url`, and whose ZIP (`zip_url`) contains `dialogue.wav`,
    `lines/NN_character.wav`, `manifest.json` and `README.txt`. Each call
    creates a new export; previous exports stay listed on the project."""
    project = _project_or_404(project_id)
    lines = project["lines"]
    if not lines:
        raise HTTPException(400, "Project has no dialogue lines")
    silence = project["silence_sec"] if body.silence_sec is None else body.silence_sec
    if not (0 <= silence <= 10):
        raise HTTPException(400, "silence_sec must be between 0 and 10")
    missing = []
    line_data = []
    for line in lines:
        gen = db.get_generation(line["current_generation_id"]) if line.get("current_generation_id") else None
        if not gen or gen["status"] != "done" or not gen.get("audio_path"):
            missing.append(line["position"] + 1)
            continue
        wav_path = DATA_DIR / gen["audio_path"]
        if not wav_path.is_file():
            missing.append(line["position"] + 1)
            continue
        line_data.append((line, gen, wav_path))
    if missing:
        raise HTTPException(400, f"Lines not generated yet: {', '.join(str(n) for n in missing)}. Generate all lines before combining.")
    chars = {c["id"]: c for c in project["characters"]}
    voices = {v["id"]: v for v in db.list_voices()}
    export_id = db.new_id()
    export_dir = DATA_DIR / "exports" / export_id
    export_dir.mkdir(parents=True, exist_ok=True)
    combined_path = export_dir / "dialogue.wav"
    zip_path = export_dir / "session.zip"
    try:
        duration = concat_with_silence([p for _, _, p in line_data], silence, combined_path)
    except AudioError as exc:
        raise HTTPException(400, str(exc))
    manifest_lines = []
    zip_entries = []
    for idx, (line, gen, wav_path) in enumerate(line_data):
        char = chars.get(line.get("character_id") or "")
        char_name = char["name"] if char else f"Character {idx + 1}"
        if gen.get("preset_speaker"):
            voice_name = f"Preset: {gen['preset_speaker']}"
            voice_type = "preset"
        else:
            voice = voices.get(gen.get("voice_id") or "")
            voice_name = voice["name"] if voice else "Cloned voice"
            voice_type = "cloned"
        zip_name = f"lines/{idx + 1:02d}_{safe_filename(char_name, 'line')}_{line['id'][:6]}.wav"
        zip_entries.append({"abs_path": str(wav_path), "zip_name": zip_name})
        manifest_lines.append({
            "position": idx + 1,
            "line_id": line["id"],
            "character": char_name,
            "voice_name": voice_name,
            "voice_type": voice_type,
            "preset_speaker": gen.get("preset_speaker") or None,
            "text": gen["text"],
            "language": gen["language"],
            "emotion": gen.get("emotion") or "",
            "delivery": gen.get("delivery") or "",
            "instruction": gen.get("effective_instruction") or "",
            "generation_id": gen["id"],
            "model_id": gen["model_id"],
            "duration_sec": gen.get("duration_sec"),
            "generation_ms": gen.get("total_ms"),
            "rtf": gen.get("rtf"),
            "zip_name": zip_name,
        })
    manifest = {
        "export_id": export_id,
        "created_at": db.now_iso(),
        "project": {"id": project["id"], "title": project["title"], "description": project["description"]},
        "silence_sec": silence,
        "sample_rate": 24000,
        "duration_sec": round(duration, 3),
        "line_count": len(manifest_lines),
        "lines": manifest_lines,
    }
    try:
        build_export_zip(zip_path, combined_path, zip_entries, manifest)
    except Exception as exc:
        raise HTTPException(500, f"Could not build export archive: {exc}")
    export = db.create_export(
        project_id, str(combined_path.resolve()), str(zip_path.resolve()), silence, round(duration, 3), manifest, export_id=export_id
    )
    return serialize_export(export)


@router.get(
    "/projects/{project_id}/exports", response_model=list[ProjectExportResponse],
    responses=error_responses(404),
    summary="List a project's exports",
)
def list_project_exports(project_id: ProjectId) -> list[dict]:
    """Past combine results for the project, newest first (same objects as
    nested in the project detail)."""
    project = _project_or_404(project_id)
    return [serialize_export(e) for e in project.get("exports", [])]


@router.get(
    "/exports/{export_id}", response_model=ProjectExportResponse,
    responses=error_responses(404),
    summary="Get one export (metadata + manifest)",
)
def get_export(export_id: ExportId) -> dict:
    """Export metadata and manifest (line timings, instructions, per-line
    ZIP entry names) without downloading either file."""
    export = db.get_export(export_id)
    if not export:
        raise HTTPException(404, "Export not found")
    return serialize_export(export)


@router.get("/exports/{export_id}/audio", response_class=FileResponse, responses=binary_responses("audio/wav"), summary="Stream the combined dialogue WAV")
def export_audio(
    export_id: ExportId,
    download: bool = Query(False, description="true (or 1): send as a WAV attachment download; false: inline stream for playback."),
):
    """The combined dialogue WAV (24 kHz mono, silence between lines).
    Supports HTTP Range requests for seeking."""
    export = db.get_export(export_id)
    if not export:
        raise HTTPException(404, "Export not found")
    path = DATA_DIR / "exports" / export_id / "dialogue.wav"
    if not path.is_file():
        raise HTTPException(404, "Export audio is missing on disk")
    project = db.get_project(export["project_id"])
    stem = safe_filename(f"dialogue_{(project or {}).get('title', 'export')}", "dialogue")
    return FileResponse(str(path), media_type="audio/wav", filename=f"{stem}.wav" if download else None)


@router.get("/exports/{export_id}/download", response_class=FileResponse, responses=binary_responses("application/zip"), summary="Download the export ZIP (dialogue.wav + lines + manifest.json)")
def export_download(export_id: ExportId):
    """The export ZIP: `dialogue.wav`, `lines/NN_character.wav` per line,
    `manifest.json` (line timings/instructions/models) and `README.txt`."""
    export = db.get_export(export_id)
    if not export:
        raise HTTPException(404, "Export not found")
    path = DATA_DIR / "exports" / export_id / "session.zip"
    if not path.is_file():
        raise HTTPException(404, "Export archive is missing on disk")
    project = db.get_project(export["project_id"])
    stem = safe_filename(f"dialogue_{(project or {}).get('title', 'export')}", "dialogue")
    return FileResponse(str(path), media_type="application/zip", filename=f"{stem}.zip")
