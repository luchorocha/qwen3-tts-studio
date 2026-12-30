"""JSON serializers for API responses."""
from __future__ import annotations

import json

from . import db
from .config import MODEL_REGISTRY


def serialize_reference(ref: dict, voice_name: str = "") -> dict:
    out = dict(ref)
    out["is_default"] = bool(ref.get("is_default"))
    out["x_vector_only"] = bool(ref.get("x_vector_only"))
    out["audio_url"] = f"/api/references/{ref['id']}/audio"
    out["download_url"] = f"/api/references/{ref['id']}/audio?download=1"
    if voice_name:
        out["voice_name"] = voice_name
    # Do not leak server paths to the browser.
    out.pop("wav_path", None)
    out.pop("original_path", None)
    return out


def serialize_voice(voice: dict) -> dict:
    out = dict(voice)
    refs = voice.get("references") or []
    out["references"] = [serialize_reference(r, voice["name"]) for r in refs]
    out["reference_count"] = len(refs)
    return out


def serialize_generation(gen: dict, voices_map: dict | None = None) -> dict:
    out = dict(gen)
    try:
        out["params"] = json.loads(gen.get("params_json") or "{}")
    except Exception:
        out["params"] = {}
    out.pop("params_json", None)
    gid = gen["id"]
    done = gen.get("status") == "done" and gen.get("audio_path")
    out["audio_url"] = f"/api/generations/{gid}/audio" if done else None
    out["download_url"] = f"/api/generations/{gid}/audio?download=1" if done else None
    meta = MODEL_REGISTRY.get(gen.get("model_id"), {})
    out["model_label"] = meta.get("label", gen.get("model_id"))
    out["model_kind"] = meta.get("kind", "base")
    if voices_map is not None and gen.get("voice_id"):
        voice = voices_map.get(gen["voice_id"])
        out["voice_name"] = voice["name"] if voice else None
    return out


def serialize_export(export: dict) -> dict:
    out = dict(export)
    try:
        out["manifest"] = json.loads(export.get("manifest_json") or "{}")
    except Exception:
        out["manifest"] = {}
    out.pop("manifest_json", None)
    eid = export["id"]
    out["audio_url"] = f"/api/exports/{eid}/audio"
    out["download_url"] = f"/api/exports/{eid}/download"
    out["zip_url"] = f"/api/exports/{eid}/download"
    return out


def serialize_character(character: dict) -> dict:
    return dict(character)


def serialize_line(line: dict) -> dict:
    l = dict(line)
    try:
        l["params"] = json.loads(line.get("params_json") or "{}")
    except Exception:
        l["params"] = {}
    l.pop("params_json", None)
    gen = db.get_generation(line["current_generation_id"]) if line.get("current_generation_id") else None
    l["current_generation"] = serialize_generation(gen) if gen else None
    l["audio_url"] = l["current_generation"]["audio_url"] if l["current_generation"] else None
    l["download_url"] = l["current_generation"]["download_url"] if l["current_generation"] else None
    return l


def serialize_project(project: dict) -> dict:
    out = dict(project)
    out.pop("manifest_json", None)
    out["characters"] = [serialize_character(c) for c in project.get("characters", [])]
    out["exports"] = [serialize_export(e) for e in project.get("exports", [])]
    out["lines"] = [serialize_line(line) for line in project.get("lines", [])]
    return out
