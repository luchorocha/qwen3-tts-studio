"""Dialogue projects, characters, lines, generation, combine and export."""
from __future__ import annotations

import json
import shutil

from fastapi import APIRouter, HTTPException

from pydantic import BaseModel, Field
from fastapi.responses import FileResponse

from ..api_docs import binary_responses
from .. import db, runtime
from ..audio import AudioError, build_export_zip, concat_with_silence, safe_filename, wav_duration
from ..config import CUSTOM_VOICE_MODEL, DATA_DIR, MODEL_REGISTRY, model_installed
from ..settings import get_default_base_model
from ..serializers import serialize_export, serialize_generation, serialize_project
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
    title: str = Field(..., min_length=1, max_length=120)
    description: str = ""
    base_model_id: str | None = None
    silence_sec: float = 0.6


class ProjectUpdate(BaseModel):
    title: str | None = None
    description: str | None = None
    base_model_id: str | None = None
    silence_sec: float | None = None


@router.get("/projects")
def list_projects() -> list[dict]:
    return db.list_projects()


@router.post("/projects", status_code=201)
def create_project(body: ProjectCreate) -> dict:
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


@router.get("/projects/{project_id}")
def get_project(project_id: str) -> dict:
    return serialize_project(_project_or_404(project_id))


@router.patch("/projects/{project_id}")
def update_project(project_id: str, body: ProjectUpdate) -> dict:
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


@router.delete("/projects/{project_id}")
def delete_project(project_id: str) -> dict:
    project = _project_or_404(project_id)
    for exp in project.get("exports", []):
        exp_dir = DATA_DIR / "exports" / exp["id"]
        shutil.rmtree(exp_dir, ignore_errors=True)
    db.delete_project(project_id)
    return {"deleted": True, "id": project_id}


# ------------------------------------------------------------------ characters
class CharacterCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    voice_id: str | None = None
    preset_speaker: str | None = None
    color: str = "#6366f1"


class CharacterUpdate(BaseModel):
    name: str | None = None
    voice_id: str | None = None
    preset_speaker: str | None = None
    color: str | None = None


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


@router.post("/projects/{project_id}/characters", status_code=201)
def create_character(project_id: str, body: CharacterCreate) -> dict:
    _project_or_404(project_id)
    fields = _validate_character_fields(body.model_dump())
    return db.create_character(
        project_id, fields["name"], fields.get("voice_id"), fields.get("preset_speaker") or "", body.color or "#6366f1"
    )


@router.patch("/characters/{char_id}")
def update_character(char_id: str, body: CharacterUpdate) -> dict:
    if not db.get_character(char_id):
        raise HTTPException(404, "Character not found")
    fields = _validate_character_fields(body.model_dump(exclude_unset=True))
    return db.update_character(char_id, fields)


@router.delete("/characters/{char_id}")
def delete_character(char_id: str) -> dict:
    if not db.delete_character(char_id):
        raise HTTPException(404, "Character not found")
    return {"deleted": True, "id": char_id}


# ----------------------------------------------------------------------- lines
class LineCreate(BaseModel):
    character_id: str | None = None
    text: str = ""
    language: str = "Spanish"
    emotion: str = ""
    delivery: str = ""
    params: dict = Field(default_factory=dict)


class LineUpdate(BaseModel):
    character_id: str | None = None
    text: str | None = None
    language: str | None = None
    emotion: str | None = None
    delivery: str | None = None
    params: dict | None = None


class ReorderBody(BaseModel):
    line_ids: list[str]


def _check_character_project(project_id: str, char_id: str | None) -> None:
    if not char_id:
        return
    char = db.get_character(char_id)
    if not char or char["project_id"] != project_id:
        raise HTTPException(400, "Character does not belong to this project")


@router.post("/projects/{project_id}/lines", status_code=201)
def create_line(project_id: str, body: LineCreate) -> dict:
    _project_or_404(project_id)
    _check_character_project(project_id, body.character_id)
    try:
        text = validate_text(body.text, allow_empty=True)
        language = canonical_language(body.language)
        params = _clean_params_with_seed(body.params)
    except ValidationError as exc:
        raise HTTPException(400, str(exc))
    line = db.create_line(
        project_id, body.character_id, text, language, body.emotion.strip(), body.delivery.strip(), params
    )
    ser = serialize_project(_project_or_404(project_id))
    return next(l for l in ser["lines"] if l["id"] == line["id"])


@router.patch("/lines/{line_id}")
def update_line(line_id: str, body: LineUpdate) -> dict:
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
            fields["params_json"] = json.dumps(_clean_params_with_seed(fields.pop("params")), ensure_ascii=False)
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


@router.delete("/lines/{line_id}")
def delete_line(line_id: str) -> dict:
    if not db.get_line(line_id):
        raise HTTPException(404, "Line not found")
    db.delete_line(line_id)
    return {"deleted": True, "id": line_id}


@router.post("/projects/{project_id}/lines/reorder")
def reorder_lines(project_id: str, body: ReorderBody) -> dict:
    _project_or_404(project_id)
    try:
        db.reorder_lines(project_id, body.line_ids)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return serialize_project(_project_or_404(project_id))


# ------------------------------------------------------------------ generation
class ProjectGenerateBody(BaseModel):
    line_ids: list[str] | None = None
    only_missing: bool = True


class CombineBody(BaseModel):
    silence_sec: float | None = None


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


@router.post("/lines/{line_id}/generate", status_code=201)
def generate_line(line_id: str) -> dict:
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


@router.post("/projects/{project_id}/generate", status_code=201)
def generate_project(project_id: str, body: ProjectGenerateBody) -> dict:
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
    skipped = [l for l in targets if l.get("status") in ("queued", "generating")]
    targets = [l for l in targets if l.get("status") not in ("queued", "generating")]
    if not targets:
        return {"generations": [], "skipped": [l["id"] for l in skipped]}
    for line in targets:
        _prevalidate_line(project, line)
    created = []
    for line in targets:
        try:
            gen = enqueue_line(project, line)
            created.append(serialize_generation(gen))
        except db.LineConflict:
            skipped.append(line)
        except ValidationError as exc:
            raise HTTPException(400, f"Line {line['position'] + 1}: {exc}")
    return {"generations": created, "skipped": [l["id"] for l in skipped]}


# --------------------------------------------------------------------- combine
@router.post("/projects/{project_id}/combine", status_code=201)
def combine_project(project_id: str, body: CombineBody) -> dict:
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


@router.get("/exports/{export_id}/audio", response_class=FileResponse, responses=binary_responses("audio/wav"))
def export_audio(export_id: str, download: int = 0):
    export = db.get_export(export_id)
    if not export:
        raise HTTPException(404, "Export not found")
    path = DATA_DIR / "exports" / export_id / "dialogue.wav"
    if not path.is_file():
        raise HTTPException(404, "Export audio is missing on disk")
    project = db.get_project(export["project_id"])
    stem = safe_filename(f"dialogue_{(project or {}).get('title', 'export')}", "dialogue")
    return FileResponse(str(path), media_type="audio/wav", filename=f"{stem}.wav" if download else None)


@router.get("/exports/{export_id}/download", response_class=FileResponse, responses=binary_responses("application/zip"))
def export_download(export_id: str):
    export = db.get_export(export_id)
    if not export:
        raise HTTPException(404, "Export not found")
    path = DATA_DIR / "exports" / export_id / "session.zip"
    if not path.is_file():
        raise HTTPException(404, "Export archive is missing on disk")
    project = db.get_project(export["project_id"])
    stem = safe_filename(f"dialogue_{(project or {}).get('title', 'export')}", "dialogue")
    return FileResponse(str(path), media_type="application/zip", filename=f"{stem}.zip")
