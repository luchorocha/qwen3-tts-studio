"""Validation and normalization helpers for API payloads."""
from __future__ import annotations

import copy
from typing import Any

from .config import (
    CUSTOM_VOICE_SPEAKERS,
    DEFAULT_PARAMS,
    MAX_TEXT_CHARS,
    MODEL_REGISTRY,
    PARAM_LIMITS,
    STT_LANGUAGES,
    SUPPORTED_LANGUAGES,
)

SPEAKER_IDS = {s["id"] for s in CUSTOM_VOICE_SPEAKERS}
_LANG_MAP = {lang.lower(): lang for lang in SUPPORTED_LANGUAGES}
_STT_LANG_MAP = {}
for _item in STT_LANGUAGES:
    _STT_LANG_MAP[_item["code"].lower()] = _item["code"]
    _STT_LANG_MAP[_item["name"].lower()] = _item["code"]


class ValidationError(ValueError):
    pass


def canonical_language(language: str | None) -> str:
    value = (language or "Spanish").strip()
    if value.lower() in _LANG_MAP:
        return _LANG_MAP[value.lower()]
    raise ValidationError(f"Unsupported language '{language}'. Supported: {', '.join(SUPPORTED_LANGUAGES)}")


def canonical_stt_language(language: str | None) -> str | None:
    """Map an STT language (app name like 'Spanish', Whisper code like 'es',
    or ''/'auto') to a Whisper language code; None means auto-detect."""
    value = (language or "").strip()
    if not value or value.lower() == "auto":
        return None
    code = _STT_LANG_MAP.get(value.lower())
    if code is None:
        raise ValidationError(
            f"Unsupported STT language '{language}'. Supported: auto, "
            + ", ".join(f"{i['name']} ({i['code']})" for i in STT_LANGUAGES)
        )
    return code


def validate_text(text: str | None, allow_empty: bool = False) -> str:
    value = (text or "").strip()
    if not value and not allow_empty:
        raise ValidationError("Text cannot be empty")
    if len(value) > MAX_TEXT_CHARS:
        raise ValidationError(f"Text is too long ({len(value)} chars). Maximum is {MAX_TEXT_CHARS} characters; split long passages into multiple lines.")
    return value


def canonical_speaker(speaker: str | None) -> str:
    value = (speaker or "").strip()
    for sid in SPEAKER_IDS:
        if sid.lower() == value.lower():
            return sid
    raise ValidationError(f"Unsupported preset speaker '{speaker}'")


def validate_params(params: dict[str, Any] | None) -> dict[str, Any]:
    merged = copy.deepcopy(DEFAULT_PARAMS)
    if params:
        for key, val in params.items():
            if key in ("seed",):
                continue
            if key not in merged:
                raise ValidationError(f"Unknown generation parameter: {key}")
            if val is None:
                continue
            merged[key] = val
    for key, (lo, hi) in PARAM_LIMITS.items():
        if key not in merged:
            continue
        val = merged[key]
        if isinstance(val, bool):
            raise ValidationError(f"Parameter {key} must be a number")
        try:
            num = float(val)
        except Exception as exc:
            raise ValidationError(f"Parameter {key} must be a number") from exc
        if num < lo or num > hi:
            raise ValidationError(f"Parameter {key} must be between {lo} and {hi}")
        if key in ("top_k", "max_new_tokens", "subtalker_top_k"):
            if int(num) != num:
                raise ValidationError(f"Parameter {key} must be an integer")
            merged[key] = int(num)
        else:
            merged[key] = round(num, 4)
    for key in ("do_sample", "subtalker_dosample"):
        if not isinstance(merged.get(key), bool):
            raise ValidationError(f"Parameter {key} must be a boolean")
    return merged


def validate_seed(seed: Any) -> int | None:
    if seed is None or seed == "":
        return None
    try:
        value = int(seed)
    except Exception as exc:
        raise ValidationError("Seed must be an integer") from exc
    if value < 0 or value > 2**31 - 1:
        raise ValidationError("Seed must be between 0 and 2147483647")
    return value


def resolve_model(model_id: str | None, kind: str) -> str:
    model_id = (model_id or "").strip()
    if not model_id:
        model_id = "Qwen3-TTS-12Hz-0.6B-Base" if kind == "base" else "Qwen3-TTS-12Hz-1.7B-CustomVoice"
    meta = MODEL_REGISTRY.get(model_id)
    if not meta:
        raise ValidationError(f"Unknown model '{model_id}'")
    if kind == "base" and meta["kind"] != "base":
        base_ids = ", ".join(k for k, v in MODEL_REGISTRY.items() if v["kind"] == "base")
        raise ValidationError(f"Voice cloning requires a Base model ({base_ids})")
    if kind == "custom_voice" and meta["kind"] != "custom_voice":
        raise ValidationError("Preset speakers with instructions require the CustomVoice 1.7B model")
    return model_id


def parse_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    return str(value).strip().lower() in ("1", "true", "yes", "on")
