"""Options, system status and model management endpoints."""
from __future__ import annotations

import os
import platform
import shutil
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from .. import db, runtime
from ..config import (
    CUSTOM_VOICE_MODEL,
    CUSTOM_VOICE_SPEAKERS,
    DATA_DIR,
    DEFAULT_PARAMS,
    DEVICE,
    MAX_TEXT_CHARS,
    MODEL_REGISTRY,
    MODELS_DIR,
    PARAM_LIMITS,
    SUPPORTED_LANGUAGES,
    THREADS,
    ensure_dirs,
    engine_package_available,
    model_dir,
    model_installed,
)
from ..directions import DELIVERIES, EMOTIONS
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


@router.get("/options")
def options() -> dict:
    return {
        "emotions": EMOTIONS,
        "deliveries": DELIVERIES,
        "languages": SUPPORTED_LANGUAGES,
        "speakers": CUSTOM_VOICE_SPEAKERS,
        "default_params": DEFAULT_PARAMS,
        "param_limits": PARAM_LIMITS,
        "models": _models_info(),
        "default_base_model": get_default_base_model(),
        "custom_voice_model": CUSTOM_VOICE_MODEL,
        "max_text_chars": MAX_TEXT_CHARS,
        "threads": THREADS,
        "device": DEVICE,
        "models_dir": str(MODELS_DIR),
    }


@router.get("/health")
def health() -> dict:
    # Kept intentionally lightweight (indexed GROUP BY + one primary-key
    # lookup): the mobile UI polls this from every page.  Do NOT swap this
    # for /api/system/status, which runs psutil + a recursive disk scan.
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


@router.get("/system/status")
def system_status() -> dict:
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
    model_id: str | None = None
    action: str = "load"  # "load" | "unload"


@router.post("/system/load-model")
async def load_model(body: LoadModelBody) -> dict:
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
    model_id: str | None = None


@router.post("/system/default-base-model")
def set_default_base(body: DefaultBaseModelBody) -> dict:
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


@router.get("/system/worker-log")
def worker_log(lines: int = Query(50, ge=1, le=500)) -> dict:
    path = DATA_DIR / "logs" / "worker.log"
    if not path.is_file():
        return {"lines": []}
    try:
        content = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return {"lines": []}
    return {"lines": content[-lines:]}
