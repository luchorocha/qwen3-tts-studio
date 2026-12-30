#!/usr/bin/env python3
"""Download / verify official Qwen3-TTS model weights (outside the repo).

Usage:
    .venv/bin/python scripts/download_models.py --list
    .venv/bin/python scripts/download_models.py --models Qwen3-TTS-12Hz-0.6B-Base
    .venv/bin/python scripts/download_models.py --all-models
    .venv/bin/python scripts/download_models.py --check

Weights are stored in QWEN_TTS_MODELS_DIR (default ~/.local/share/qwen3-tts/models),
never inside the repository. Models are Apache-2.0.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.config import (  # noqa: E402
    DEFAULT_BASE_MODEL,
    DEFAULT_STT_MODEL,
    MODEL_REGISTRY,
    MODELS_DIR,
    STT_MODEL_REGISTRY,
    model_dir,
    model_installed,
    stt_model_dir,
    stt_model_installed,
)


def dir_size_mb(path: Path) -> float:
    total = 0
    try:
        for p in path.rglob("*"):
            if p.is_file() and not p.is_symlink():
                total += p.stat().st_size
    except OSError:
        pass
    return round(total / 1e6, 1)


def print_table() -> None:
    print(f"Models directory: {MODELS_DIR}")
    print(f"{'installed':<10} {'size_mb':>9}  {'model id':<38} kind          flags")
    for model_id, meta in MODEL_REGISTRY.items():
        installed = model_installed(model_id)
        size = dir_size_mb(model_dir(model_id)) if model_dir(model_id).exists() else 0
        flags = []
        if meta.get("default"):
            flags.append("default")
        if meta.get("backend", "qwen3_tts") != "qwen3_tts":
            flags.append(meta["backend"])
        if meta.get("experimental"):
            flags.append("experimental")
        if meta.get("supports_clone"):
            flags.append("clone")
        if meta.get("supports_instruct"):
            flags.append("instruct")
        print(
            f"{'yes' if installed else 'no':<10} {size:>9.1f}  {model_id:<38} {meta['kind']:<13} {','.join(flags)}"
        )
    print()
    print("Speech-to-text models (faster-whisper / CTranslate2):")
    print(f"{'installed':<10} {'size_mb':>9}  {'model id':<38} kind          flags")
    for model_id, meta in STT_MODEL_REGISTRY.items():
        installed = stt_model_installed(model_id)
        path = stt_model_dir(model_id)
        size = dir_size_mb(path) if path.exists() else 0
        flags = ["default"] if meta.get("default") else []
        print(f"{'yes' if installed else 'no':<10} {size:>9.1f}  {model_id:<38} {'stt':<13} {','.join(flags)}")


def _registry_entry(model_id: str):
    """(meta, dest_dir, installed) for either registry, or (None, None, False)."""
    if model_id in MODEL_REGISTRY:
        return MODEL_REGISTRY[model_id], model_dir(model_id), model_installed(model_id)
    if model_id in STT_MODEL_REGISTRY:
        return STT_MODEL_REGISTRY[model_id], stt_model_dir(model_id), stt_model_installed(model_id)
    return None, None, False


def download(model_id: str) -> bool:
    meta, dest, installed = _registry_entry(model_id)
    if not meta:
        print(f"Unknown model id: {model_id}", file=sys.stderr)
        return False
    dest.mkdir(parents=True, exist_ok=True)
    if installed:
        print(f"[ok] {model_id} already installed at {dest} ({dir_size_mb(dest)} MB)")
        return True
    try:
        from huggingface_hub import snapshot_download
    except ImportError:
        print(
            "huggingface_hub is missing. Run scripts/install.sh first (or use the project's .venv python).",
            file=sys.stderr,
        )
        return False
    print(f"[..] Downloading {meta['repo_id']} -> {dest}")
    print(f"     Approx {meta['approx_download_mb']} MB. This is a one-time download; afterwards the app runs offline.")
    if os.environ.get("HF_HUB_OFFLINE") == "1":
        print(
            "HF_HUB_OFFLINE=1 is set; unset it for the download step:\n"
            f"  env -u HF_HUB_OFFLINE -u TRANSFORMERS_OFFLINE .venv/bin/python scripts/download_models.py --models {model_id}",
            file=sys.stderr,
        )
        return False
    try:
        snapshot_download(
            repo_id=meta["repo_id"],
            local_dir=str(dest),
            local_dir_use_symlinks=False,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"[!!] Download failed for {model_id}: {exc}", file=sys.stderr)
        return False
    _meta, _dest, installed = _registry_entry(model_id)
    if not installed:
        print(
            f"[!!] Download finished but {dest} does not contain the expected model files "
            "(config.json + model.safetensors for TTS, config.json + model.bin for STT).",
            file=sys.stderr,
        )
        return False
    print(f"[ok] {model_id} installed ({dir_size_mb(dest)} MB) at {dest}")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="Download Qwen3-TTS models for Qwen3-TTS Studio")
    parser.add_argument("--models", nargs="+", default=None, help="Model id(s) to download (TTS or STT ids)")
    parser.add_argument("--all-models", action="store_true", help="Download every registered TTS model (STT models excluded)")
    parser.add_argument("--stt", action="store_true", help=f"Download the default STT model ({DEFAULT_STT_MODEL})")
    parser.add_argument("--list", action="store_true", help="List registered models and installed state")
    parser.add_argument("--check", action="store_true", help="Exit non-zero if any requested/default model is missing")
    args = parser.parse_args()

    if args.list:
        print_table()
        return 0

    if args.check:
        target_ids = args.models or [DEFAULT_BASE_MODEL]
        missing = [mid for mid in target_ids if not _registry_entry(mid)[2]]
        if missing:
            print("Missing models: " + ", ".join(missing), file=sys.stderr)
            return 1
        print("All requested models are installed.")
        return 0

    if args.stt:
        targets = [DEFAULT_STT_MODEL]
    elif args.all_models:
        targets = list(MODEL_REGISTRY.keys())
    elif args.models:
        targets = []
        for raw in args.models:
            for piece in raw.split(","):
                piece = piece.strip()
                if piece:
                    targets.append(piece)
    else:
        targets = [DEFAULT_BASE_MODEL]

    ok = True
    for mid in targets:
        ok = download(mid) and ok
    print()
    print_table()
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
