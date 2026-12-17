"""Central configuration for the Qwen3-TTS Studio backend.

No heavy dependencies (torch, fastapi) are imported here so that the
inference worker can reuse the model registry without loading the API stack.
"""
from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]
BACKEND_DIR = BASE_DIR / "backend"
FRONTEND_DIST = BASE_DIR / "frontend" / "dist"


def _env_path(name: str, default: Path) -> Path:
    value = os.environ.get(name)
    return Path(value).expanduser().resolve() if value else default


DATA_DIR = _env_path("QWEN_TTS_DATA_DIR", BASE_DIR / "data")
MODELS_DIR = _env_path(
    "QWEN_TTS_MODELS_DIR", Path.home() / ".local" / "share" / "qwen3-tts" / "models"
)

HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8000"))

# One thread per logical CPU by default (16 on the target laptop); override with
# QWEN_TTS_THREADS. PyTorch uses this for intra-op parallelism.
THREADS = int(os.environ.get("QWEN_TTS_THREADS", str(os.cpu_count() or 4)))

# CPU is the tested, stable path on gfx90c. "auto"/"cuda"/"rocm" are accepted
# for portability but fall back to CPU when no compatible device is present.
DEVICE = os.environ.get("QWEN_TTS_DEVICE", "cpu").lower()

DEFAULT_BASE_MODEL = "Qwen3-TTS-12Hz-0.6B-Base"
CUSTOM_VOICE_MODEL = "Qwen3-TTS-12Hz-1.7B-CustomVoice"

# Only models that are useful for this app are registered. 0.6B-CustomVoice is
# intentionally omitted from the selectable registry: it supports neither voice
# cloning nor instruction control (upstream code sets instruct=None for 0b6).
MODEL_REGISTRY: dict[str, dict] = {
    "Qwen3-TTS-12Hz-0.6B-Base": {
        "repo_id": "Qwen/Qwen3-TTS-12Hz-0.6B-Base",
        "dir_name": "Qwen3-TTS-12Hz-0.6B-Base",
        "kind": "base",
        "size": "0.6B",
        "supports_clone": True,
        "supports_instruct": False,
        "default": True,
        "approx_download_mb": 2500,
        "approx_ram_gb": 7.6,
        "approx_rtf": 6.6,
        "label": "Base 0.6B — voice cloning (default)",
        "description": "Smallest official Base model. Voice cloning only; no instruction channel.",
    },
    "Qwen3-TTS-12Hz-1.7B-Base": {
        "repo_id": "Qwen/Qwen3-TTS-12Hz-1.7B-Base",
        "dir_name": "Qwen3-TTS-12Hz-1.7B-Base",
        "kind": "base",
        "size": "1.7B",
        "supports_clone": True,
        "supports_instruct": False,
        "default": False,
        "approx_download_mb": 4500,
        "approx_ram_gb": 11.5,
        "approx_rtf": 11.4,
        "label": "Base 1.7B — higher-quality voice cloning (optional)",
        "description": "Larger Base model. Voice cloning only; no instruction channel. ~1.7x slower on CPU.",
    },
    "Qwen3-TTS-12Hz-1.7B-CustomVoice": {
        "repo_id": "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice",
        "dir_name": "Qwen3-TTS-12Hz-1.7B-CustomVoice",
        "kind": "custom_voice",
        "size": "1.7B",
        "supports_clone": False,
        "supports_instruct": True,
        "default": False,
        "approx_download_mb": 4500,
        "approx_ram_gb": 11.5,
        "approx_rtf": 11.0,
        "label": "CustomVoice 1.7B — expressive presets (optional)",
        "description": "9 preset speakers with real natural-language emotion/delivery instructions. Does not clone voices.",
    },
}

CUSTOM_VOICE_SPEAKERS = [
    {"id": "Vivian", "description": "Bright, slightly edgy young female voice", "native_language": "Chinese"},
    {"id": "Serena", "description": "Warm, gentle young female voice", "native_language": "Chinese"},
    {"id": "Uncle_Fu", "description": "Seasoned male voice, low mellow timbre", "native_language": "Chinese"},
    {"id": "Dylan", "description": "Youthful Beijing male voice", "native_language": "Beijing dialect"},
    {"id": "Eric", "description": "Lively Chengdu male voice, slightly husky", "native_language": "Sichuan dialect"},
    {"id": "Ryan", "description": "Dynamic male voice with strong rhythmic drive", "native_language": "English"},
    {"id": "Aiden", "description": "Sunny American male voice, clear midrange", "native_language": "English"},
    {"id": "Ono_Anna", "description": "Playful Japanese female voice", "native_language": "Japanese"},
    {"id": "Sohee", "description": "Warm Korean female voice with rich emotion", "native_language": "Korean"},
]

SUPPORTED_LANGUAGES = [
    "Auto",
    "Spanish",
    "English",
    "Chinese",
    "Japanese",
    "Korean",
    "German",
    "French",
    "Italian",
    "Portuguese",
    "Russian",
]

DEFAULT_PARAMS: dict = {
    "do_sample": True,
    "temperature": 0.9,
    "top_k": 50,
    "top_p": 1.0,
    "repetition_penalty": 1.05,
    "max_new_tokens": 1024,
    "subtalker_dosample": True,
    "subtalker_temperature": 0.9,
    "subtalker_top_k": 50,
    "subtalker_top_p": 1.0,
}
PARAM_LIMITS = {
    "temperature": (0.05, 2.0),
    "top_k": (0, 200),
    "top_p": (0.05, 1.0),
    "repetition_penalty": (0.8, 2.0),
    "max_new_tokens": (32, 4096),
    "subtalker_temperature": (0.05, 2.0),
    "subtalker_top_k": (0, 200),
    "subtalker_top_p": (0.05, 1.0),
}

MAX_TEXT_CHARS = 800
MAX_UPLOAD_BYTES = 100 * 1024 * 1024
ALLOWED_AUDIO_EXTENSIONS = {".wav", ".mp3", ".m4a", ".flac", ".ogg", ".webm", ".aac", ".opus"}


def model_dir(model_id: str) -> Path:
    meta = MODEL_REGISTRY.get(model_id)
    if not meta:
        raise KeyError(f"Unknown model id: {model_id}")
    return MODELS_DIR / meta["dir_name"]


def model_installed(model_id: str) -> bool:
    path = model_dir(model_id)
    return (path / "config.json").is_file() and (path / "model.safetensors").is_file()


def ensure_dirs() -> None:
    for sub in [
        DATA_DIR,
        DATA_DIR / "voices",
        DATA_DIR / "audio",
        DATA_DIR / "exports",
        DATA_DIR / "logs",
        DATA_DIR / "tmp",
        MODELS_DIR,
    ]:
        sub.mkdir(parents=True, exist_ok=True)
