"""Emotion and delivery direction presets.

Important: Base (voice-cloning) models do NOT accept an instruction prompt.
These directions are converted into a natural-language instruction only for
CustomVoice 1.7B. For Base models the UI explains that the direction can only
guide reference-variant selection and is otherwise not natively supported.
"""
from __future__ import annotations

# Values are stable IDs used in the DB/API; labels are shown in the UI.
EMOTIONS: list[dict[str, str]] = [
    {"id": "fear", "label": "Fear and anxiety", "instruction": "terrified and anxious, voice trembling with fear"},
    {"id": "happiness", "label": "Happiness and excitement", "instruction": "very happy and excited, bright and energetic"},
    {"id": "sadness", "label": "Sadness and crying", "instruction": "deeply sad and tearful, as if about to cry"},
    {"id": "anger", "label": "Anger and frustration", "instruction": "furious and frustrated, voice sharp with anger"},
    {"id": "calm", "label": "Calm and intimate", "instruction": "calm, gentle and intimate, speaking softly and closely"},
    {"id": "suspense", "label": "Suspense and tension", "instruction": "tense and suspenseful, hushed and dramatic"},
    {"id": "hesitation", "label": "Hesitation and uncertainty", "instruction": "hesitant and uncertain, pausing and faltering"},
    {"id": "breathless", "label": "Breathless speech", "instruction": "breathless, panting as if out of breath"},
]

DELIVERIES: list[dict[str, str]] = [
    {"id": "whisper", "label": "Whispering", "instruction": "in a whisper, very quiet and breathy"},
    {"id": "shout", "label": "Shouting", "instruction": "shouting loudly with full force"},
    {"id": "intimate", "label": "Intimate / close", "instruction": "softly and closely, as if speaking into someone's ear"},
    {"id": "tense", "label": "Suspenseful / tense", "instruction": "with tense, measured pacing and dramatic pauses"},
    {"id": "hesitant", "label": "Hesitant / pausing", "instruction": "hesitantly, with pauses and stumbles"},
    {"id": "breathless", "label": "Breathless", "instruction": "breathlessly, as if panting"},
    {"id": "fast", "label": "Fast", "instruction": "at a fast, urgent pace"},
    {"id": "slow", "label": "Slow", "instruction": "slowly and deliberately"},
]

_EMOTION_MAP = {e["id"]: e for e in EMOTIONS}
_DELIVERY_MAP = {d["id"]: d for d in DELIVERIES}


def describe_emotion(value: str) -> str:
    value = (value or "").strip()
    if not value:
        return ""
    item = _EMOTION_MAP.get(value.lower())
    return item["instruction"] if item else value


def describe_delivery(value: str) -> str:
    value = (value or "").strip()
    if not value:
        return ""
    item = _DELIVERY_MAP.get(value.lower())
    return item["instruction"] if item else value


def build_instruction(emotion: str, delivery: str, language: str = "Spanish") -> str:
    """Build an English instruction for CustomVoice 1.7B."""
    parts = []
    emo = describe_emotion(emotion)
    if emo:
        parts.append(f"Emotion: {emo}.")
    dele = describe_delivery(delivery)
    if dele:
        parts.append(f"Delivery: {dele}.")
    if not parts:
        return ""
    spoken = (language or "").strip()
    if not spoken or spoken.lower() == "auto":
        return " ".join(parts) + " Speak the line naturally, fully acting out the requested style."
    return " ".join(parts) + f" Speak the line in {spoken} naturally, fully acting out the requested style."


def emotion_label(value: str) -> str:
    item = _EMOTION_MAP.get((value or "").strip().lower())
    return item["label"] if item else (value or "")


def delivery_label(value: str) -> str:
    item = _DELIVERY_MAP.get((value or "").strip().lower())
    return item["label"] if item else (value or "")
