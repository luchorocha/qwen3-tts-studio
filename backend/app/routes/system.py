"""Options, system status and model management endpoints."""
from __future__ import annotations

import os
import platform
import shutil
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from ..api_docs import error_responses
from .. import db, runtime
from ..config import (
    CUSTOM_VOICE_MODEL,
    CUSTOM_VOICE_SPEAKERS,
    DATA_DIR,
    DEFAULT_PARAMS,
    DEFAULT_STT_MODEL,
    DEVICE,
    MAX_TEXT_CHARS,
    MODEL_REGISTRY,
    MODELS_DIR,
    PARAM_LIMITS,
    STT_LANGUAGES,
    STT_MODEL_REGISTRY,
    SUPPORTED_LANGUAGES,
    THREADS,
    ensure_dirs,
    engine_package_available,
    model_dir,
    model_installed,
    stt_model_dir,
    stt_model_installed,
)
from ..directions import DELIVERIES, EMOTIONS
from ..schemas import (
    ALL_MODEL_IDS,
    DefaultBaseModelResponse,
    HealthResponse,
    LoadModelResponse,
    OptionsResponse,
    SystemStatusResponse,
    WorkerLogResponse,
)
from ..settings import get_default_base_model, set_default_base_model

router = APIRouter(prefix="/api", tags=["system"])


def _dir_size_mb(path: Path) -> float:
    total = 0
    try:
        for p in path.rglob("*"):
            if p.is_file():
                total += p.stat().st_size
    except OSError:
        pass
    return round(total / 1e6, 1)


def _models_info() -> list[dict]:
    out = []
    for model_id, meta in MODEL_REGISTRY.items():
        path = model_dir(model_id)
        installed = model_installed(model_id)
        item = {
            "id": model_id,
            **{k: v for k, v in meta.items() if k not in ("dir_name", "repo_id")},
            "repo_id": meta["repo_id"],
            "path": str(path),
            "installed": installed,
            "backend": meta.get("backend", "qwen3_tts"),
            "engine_package_installed": engine_package_available(model_id),
            "available": engine_package_available(model_id),
            "is_default": model_id == get_default_base_model(),
            "downloaded_size_mb": _dir_size_mb(path) if installed else 0,
            "download_command": f"scripts/download_models.py --models {model_id}",
        }
        out.append(item)
    return out


def _stt_models_info() -> list[dict]:
    import importlib.util
    import os as _os

    fake = _os.environ.get("QWEN_TTS_FAKE_ENGINE", "0") == "1"
    package = all(
        importlib.util.find_spec(name) is not None
        for name in ("faster_whisper", "ctranslate2", "av")
    )
    out = []
    for model_id, meta in STT_MODEL_REGISTRY.items():
        path = stt_model_dir(model_id)
        installed = stt_model_installed(model_id)
        out.append({
            "id": model_id,
            "repo_id": meta["repo_id"],
            "size": meta.get("size"),
            "label": meta.get("label"),
            "description": meta.get("description"),
            "default": bool(meta.get("default")),
            "approx_download_mb": meta.get("approx_download_mb"),
            "approx_ram_gb": meta.get("approx_ram_gb"),
            "path": str(path),
            "installed": installed,
            "downloaded_size_mb": _dir_size_mb(path) if installed else 0,
            "engine_package_installed": package,
            "available": installed and (package or fake),
            "download_command": f"scripts/download_models.py --models {model_id}",
        })
    return out


@router.get(
    "/options", response_model=OptionsResponse,
    summary="Discover languages, speakers, models and parameter limits",
)
def options() -> dict:
    """Everything a client needs before composing requests: accepted
    languages, emotion/delivery presets (with the instruction each expands
    to), CustomVoice speakers, default sampling parameters and their allowed
    ranges, the model registry with installed/available state, and the
    app-wide default Base model. Call this first; values here are the
    canonical vocabularies used across the API."""
    return {
        "emotions": EMOTIONS,
        "deliveries": DELIVERIES,
        "languages": SUPPORTED_LANGUAGES,
        "speakers": CUSTOM_VOICE_SPEAKERS,
        "default_params": DEFAULT_PARAMS,
        "param_limits": {k: list(v) for k, v in PARAM_LIMITS.items()},
        "models": _models_info(),
        "default_base_model": get_default_base_model(),
        "custom_voice_model": CUSTOM_VOICE_MODEL,
        "max_text_chars": MAX_TEXT_CHARS,
        "threads": THREADS,
        "device": DEVICE,
        "models_dir": str(MODELS_DIR),
        "stt_models": _stt_models_info(),
        "default_stt_model": DEFAULT_STT_MODEL,
        "stt_languages": STT_LANGUAGES,
    }


@router.get(
    "/health", response_model=HealthResponse,
    summary="Lightweight health + queue snapshot (safe to poll)",
)
def health() -> dict:
    """Cheap liveness/queue snapshot for polling UIs and scripts: worker
    liveness, loaded model, queue counts and the active job's progress.
    Kept intentionally lightweight (indexed GROUP BY + one primary-key
    lookup) — do NOT swap this for `/api/system/status`, which runs psutil
    and a recursive disk scan."""
    queue = db.queue_counts()
    active_id = runtime.scheduler.current_generation_id if runtime.scheduler else None
    active_gen = db.get_generation(active_id) if active_id else None
    return {
        "status": "ok",
        "worker_alive": bool(runtime.worker and runtime.worker.alive),
        "worker_model": runtime.worker.loaded_model if runtime.worker else None,
        "scheduler_active": runtime.scheduler is not None,
        "queued_count": queue.get("queued", 0),
        "generating_count": queue.get("generating", 0),
        "active_generation_id": active_id,
        "active_progress": active_gen.get("progress") if active_gen else None,
        "active_stage": active_gen.get("stage") if active_gen else None,
    }


@router.get(
    "/system/status", response_model=SystemStatusResponse,
    summary="Full host/worker/queue diagnostics",
)
def system_status() -> dict:
    """Detailed diagnostics for the System page: host CPU/RAM/disk, worker
    state (loaded model, device, dtype, torch version, RSS/peak RSS, pid),
    queue counts plus the active job, and the model registry. This endpoint
    scans the data directory and samples psutil counters — fetch it on
    demand, not in a polling loop (use `/api/health` for that)."""
    import psutil

    ensure_dirs()
    vm = psutil.virtual_memory()
    du = shutil.disk_usage(DATA_DIR)
    worker_status = {}
    if runtime.worker:
        worker_status = dict(runtime.worker.status or {})
        worker_status["alive"] = bool(runtime.worker.alive)
        worker_status["pid"] = runtime.worker.proc.pid if runtime.worker.proc else None
    active_id = runtime.scheduler.current_generation_id if runtime.scheduler else None
    active_gen = db.get_generation(active_id) if active_id else None
    queue = db.queue_counts()
    data_size = 0
    try:
        for p in DATA_DIR.rglob("*"):
            if p.is_file():
                data_size += p.stat().st_size
    except OSError:
        pass
    return {
        "system": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "cpu_count": os.cpu_count(),
            "threads_configured": THREADS,
            "device_configured": DEVICE,
            "cpu_percent": psutil.cpu_percent(interval=0.0),
            "ram_total_mb": round(vm.total / 1024 / 1024, 0),
            "ram_used_mb": round(vm.used / 1024 / 1024, 0),
            "ram_available_mb": round(vm.available / 1024 / 1024, 0),
            "ram_percent": vm.percent,
            "disk_free_gb": round(du.free / 1e9, 1),
            "disk_total_gb": round(du.total / 1e9, 1),
            "data_dir_mb": round(data_size / 1e6, 1),
            "models_dir": str(MODELS_DIR),
        },
        "worker": worker_status,
        "default_base_model": get_default_base_model(),
        "queue": {
            "counts": queue,
            "active_generation_id": active_id,
            "active_progress": active_gen.get("progress") if active_gen else None,
            "active_stage": active_gen.get("stage") if active_gen else None,
        },
        "models": _models_info(),
    }


class LoadModelBody(BaseModel):
    model_id: str | None = Field(
        None,
        description="Registry model id to load (see `GET /api/options`). Required for `action=load`; ignored for `unload`.",
        json_schema_extra={"enum": ALL_MODEL_IDS},
        examples=["Qwen3-TTS-12Hz-0.6B-Base"],
    )
    action: Literal["load", "unload"] = Field(
        "load", description="`load` = bring `model_id` into RAM (unloading any other model first); `unload` = free the worker's model.",
    )


@router.post(
    "/system/load-model", response_model=LoadModelResponse,
    responses=error_responses(400, 409, 500, 503),
    summary="Load a model into RAM or unload it",
)
async def load_model(body: LoadModelBody) -> dict:
    """Explicitly switch the single in-RAM model. Refused (409) while any
    generation is queued or running — the queue would otherwise lose its
    loaded model mid-flight. Unknown/not-installed/missing-engine-package
    models fail with 400 including the remediation command. The returned
    `worker` object reports `already_loaded`/`load_ms` for loads and the
    worker status (with `loaded_model: null`) for unloads."""
    if runtime.worker is None:
        raise HTTPException(503, "Worker not available")
    queue = db.queue_counts()
    if runtime.scheduler and runtime.scheduler.current_generation_id:
        raise HTTPException(409, "Cannot change models while a generation is running")
    if queue.get("queued", 0) or queue.get("generating", 0):
        raise HTTPException(409, "Wait for the generation queue to finish before changing models")
    try:
        if body.action == "unload":
            data = await runtime.worker.request("unload_model", timeout=120)
        else:
            if not body.model_id or body.model_id not in MODEL_REGISTRY:
                raise HTTPException(400, "Unknown model_id")
            if not model_installed(body.model_id):
                raise HTTPException(400, f"Model {body.model_id} is not installed. Run: scripts/download_models.py --models {body.model_id}")
            if not engine_package_available(body.model_id):
                backend = MODEL_REGISTRY[body.model_id].get("backend", "qwen3_tts")
                hint = "scripts/install.sh --voxcpm" if backend == "voxcpm" else "scripts/install.sh"
                raise HTTPException(400, f"Model {body.model_id} needs the '{backend}' engine package. Run: {hint} and restart the app.")
            data = await runtime.worker.request("load_model", {"model_id": body.model_id}, timeout=300)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(500, str(exc))
    return {"ok": True, "worker": data}


class DefaultBaseModelBody(BaseModel):
    model_id: str | None = Field(
        None,
        description="Base cloning model id to make the app-wide default (must be installed and have its engine package present).",
        json_schema_extra={"enum": ALL_MODEL_IDS},
        examples=["Qwen3-TTS-12Hz-0.6B-Base"],
    )


@router.post(
    "/system/default-base-model", response_model=DefaultBaseModelResponse,
    responses=error_responses(400),
    summary="Set the app-wide default Base model",
)
def set_default_base(body: DefaultBaseModelBody) -> dict:
    """Persist the default cloning engine: new single-line generations that
    omit `model_id` and newly created dialogue projects use it. Survives
    restarts. Only Base models qualify (CustomVoice is always selected by
    using a preset speaker)."""
    model_id = (body.model_id or "").strip()
    meta = MODEL_REGISTRY.get(model_id)
    if not meta or meta["kind"] != "base":
        base_ids = ", ".join(k for k, v in MODEL_REGISTRY.items() if v["kind"] == "base")
        raise HTTPException(400, f"model_id must be a Base cloning model ({base_ids})")
    if not model_installed(model_id):
        raise HTTPException(400, f"Model {model_id} is not installed. Run: scripts/download_models.py --models {model_id}")
    if not engine_package_available(model_id):
        backend = meta.get("backend", "qwen3_tts")
        hint = "scripts/install.sh --voxcpm" if backend == "voxcpm" else "scripts/install.sh"
        raise HTTPException(400, f"Model {model_id} needs the '{backend}' engine package. Run: {hint} and restart the app.")
    set_default_base_model(model_id)
    return {"ok": True, "default_base_model": get_default_base_model()}


@router.get(
    "/system/worker-log", response_model=WorkerLogResponse,
    summary="Tail the inference worker log",
)
def worker_log(
    lines: int = Query(50, ge=1, le=500, description="How many trailing log lines to return (1–500)."),
) -> dict:
    """Last N lines of the worker's stderr log (model/library output) —
    the first place to look when a generation fails inside the engine.
    Returns an empty list when no log file exists yet."""
    path = DATA_DIR / "logs" / "worker.log"
    if not path.is_file():
        return {"lines": []}
    try:
        content = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return {"lines": []}
    return {"lines": content[-lines:]}
