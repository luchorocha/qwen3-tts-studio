"""Shared generation enqueue logic for single lines and dialogue lines."""
from __future__ import annotations

import json

from . import db, runtime
from .config import CUSTOM_VOICE_MODEL, DEFAULT_BASE_MODEL, MODEL_REGISTRY, model_installed
from .directions import build_instruction
from .validation import (
    ValidationError,
    canonical_language,
    canonical_speaker,
    resolve_model,
    validate_params,
    validate_seed,
    validate_text,
)


def ensure_installed(model_id: str) -> None:
    if not model_installed(model_id):
        meta = MODEL_REGISTRY[model_id]
        raise ValidationError(
            f"Model {model_id} is not installed. Run: scripts/download_models.py --models {model_id}"
            f" (or --all-models). Expected at {meta['dir_name']}."
        )


def enqueue_generation(
    *,
    voice_id: str | None = None,
    reference_id: str | None = None,
    preset_speaker: str | None = None,
    model_id: str | None = None,
    text: str,
    language: str = "Spanish",
    emotion: str = "",
    delivery: str = "",
    params: dict | None = None,
    seed: int | None = None,
    kind: str = "single",
    project_id: str | None = None,
    line_id: str | None = None,
) -> dict:
    text = validate_text(text)
    language = canonical_language(language)
    cleaned_params = validate_params(params)
    seed = validate_seed(seed)
    emotion = (emotion or "").strip()
    delivery = (delivery or "").strip()

    data: dict = {
        "kind": kind,
        "project_id": project_id,
        "line_id": line_id,
        "text": text,
        "language": language,
        "emotion": emotion,
        "delivery": delivery,
        "params": cleaned_params,
        "seed": seed,
    }

    if preset_speaker:
        speaker = canonical_speaker(preset_speaker)
        model = resolve_model(model_id or CUSTOM_VOICE_MODEL, "custom_voice")
        ensure_installed(model)
        data.update({
            "preset_speaker": speaker,
            "model_id": model,
            "voice_id": None,
            "reference_id": None,
            "effective_instruction": build_instruction(emotion, delivery, language),
        })
    elif voice_id:
        voice = db.get_voice(voice_id)
        if not voice:
            raise ValidationError("Selected voice profile no longer exists")
        model = resolve_model(model_id or DEFAULT_BASE_MODEL, "base")
        ensure_installed(model)
        refs = voice.get("references") or []
        if not refs:
            raise ValidationError(f"Voice '{voice['name']}' has no reference recording. Upload one in the Voices tab first.")
        if reference_id:
            ref = next((r for r in refs if r["id"] == reference_id), None)
            if not ref:
                raise ValidationError("Reference recording does not belong to the selected voice")
        else:
            ref, _matched = db.select_reference(voice_id, emotion, delivery)
        assert ref is not None
        data.update({
            "preset_speaker": "",
            "voice_id": voice_id,
            "reference_id": ref["id"],
            "model_id": model,
            "effective_instruction": "",
        })
    else:
        raise ValidationError("Choose a cloned voice profile or a preset speaker")

    gen = db.create_generation(data)
    if line_id:
        db.update_line(
            line_id,
            {
                "current_generation_id": gen["id"],
                "status": "queued",
                "progress": 0.0,
                "stage": "queued",
            },
        )
    if runtime.scheduler is not None:
        runtime.scheduler.notify()
    return gen


def enqueue_line(project: dict, line: dict, kind: str = "line") -> dict:
    char_id = line.get("character_id")
    if not char_id:
        raise ValidationError("Line has no character assigned")
    char = db.get_character(char_id)
    if not char or char["project_id"] != project["id"]:
        raise ValidationError("Line character is missing or belongs to another project")
    if not (line.get("text") or "").strip():
        raise ValidationError("Line text is empty")
    raw_params = json.loads(line.get("params_json") or "{}")
    seed = raw_params.get("seed")
    if char.get("voice_id"):
        model = project.get("base_model_id") or DEFAULT_BASE_MODEL
        return enqueue_generation(
            voice_id=char["voice_id"],
            model_id=model,
            text=line["text"],
            language=line.get("language") or "Spanish",
            emotion=line.get("emotion") or "",
            delivery=line.get("delivery") or "",
            params=raw_params,
            seed=seed,
            kind=kind,
            project_id=project["id"],
            line_id=line["id"],
        )
    if char.get("preset_speaker"):
        return enqueue_generation(
            preset_speaker=char["preset_speaker"],
            model_id=CUSTOM_VOICE_MODEL,
            text=line["text"],
            language=line.get("language") or "Spanish",
            emotion=line.get("emotion") or "",
            delivery=line.get("delivery") or "",
            params=raw_params,
            seed=seed,
            kind=kind,
            project_id=project["id"],
            line_id=line["id"],
        )
    raise ValidationError("Character has neither a voice profile nor a preset speaker")
