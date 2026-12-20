"""Standalone inference worker process (JSON Lines protocol on stdout/stdin).

All human-readable logs and library output go to stderr; only protocol
messages are written to the duplicated original stdout.
"""
from __future__ import annotations

import json
import os
import sys
import time
import traceback
from pathlib import Path

# Make sure the backend package root is importable when run as a script/module.
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import DEVICE, MODELS_DIR, THREADS, ensure_dirs  # noqa: E402
from app.config import MODEL_REGISTRY  # noqa: E402


def _backend_for(model_id: str) -> str:
    return (MODEL_REGISTRY.get(model_id) or {}).get("backend", "qwen3_tts")


class FakeEngine:
    """Fast deterministic engine for UI/API tests without loading a model."""

    def __init__(self) -> None:
        self.loaded_model: str | None = None
        self.backend: str | None = None
        self.device = "cpu"
        self.dtype_name = "fake"
        self.threads = THREADS

    def status(self) -> dict:
        return {
            "loaded_model": self.loaded_model,
            "backend": self.backend,
            "device": "cpu",
            "dtype": "fake",
            "threads": THREADS,
            "rss_mb": 0.0,
            "peak_rss_mb": 0.0,
            "warning": "FAKE ENGINE enabled (QWEN_TTS_FAKE_ENGINE=1)",
            "fake": True,
        }

    def load_model(self, model_id: str) -> dict:
        already = self.loaded_model == model_id
        time.sleep(0.05)
        self.loaded_model = model_id
        self.backend = _backend_for(model_id)
        return {
            "model_id": model_id,
            "already_loaded": already,
            "load_ms": 50.0 if not already else 0.0,
            "backend": self.backend,
            "device": "cpu",
            "dtype": "fake",
        }

    def unload_model(self) -> dict:
        self.loaded_model = None
        self.backend = None
        return self.status()

    def _generate(self, payload: dict, emit) -> dict:
        import numpy as np
        import soundfile as sf

        start = time.perf_counter()
        model_id = payload["model_id"]
        emit({"stage": "loading_model" if self.loaded_model != model_id else "preparing", "progress": 0.05, "tokens": 0})
        info = self.load_model(model_id)
        text = payload.get("text", "")
        dur = max(0.6, min(4.0, 0.25 + 0.025 * len(text)))
        for i in range(1, 5):
            time.sleep(0.05)
            emit({"stage": "generating", "progress": 0.1 + 0.8 * i / 4, "tokens": i * 6})
        sr = 24000
        t = np.arange(int(dur * sr), dtype=np.float32) / sr
        freq = 220.0 if payload.get("preset_speaker") else 330.0
        wav = (0.12 * np.sin(2 * np.pi * freq * t)).astype(np.float32)
        out_path = Path(payload["output_path"])
        out_path.parent.mkdir(parents=True, exist_ok=True)
        sf.write(str(out_path), wav, sr, subtype="PCM_16")
        total_ms = (time.perf_counter() - start) * 1000.0
        gen_ms = max(100.0, total_ms - 100.0)
        return {
            "audio_path": str(out_path),
            "sample_rate": sr,
            "duration_sec": round(dur, 3),
            "tokens": 24,
            "load_ms": 0.0 if info["already_loaded"] else info["load_ms"],
            "prompt_ms": 10.0,
            "talker_ms": round(gen_ms * 0.8, 1),
            "decode_ms": round(gen_ms * 0.2, 1),
            "total_ms": round(total_ms, 1),
            "generation_ms": round(gen_ms, 1),
            "rtf": round((gen_ms / 1000.0) / dur, 2),
            "peak_rss_mb": 0.0,
            "rss_mb": 0.0,
            "prompt_cache_hit": False,
            "model_id": model_id,
            "backend": self.backend,
            "device": "cpu",
            "threads": THREADS,
            "fake": True,
        }

    def generate_clone(self, payload: dict, emit) -> dict:
        return self._generate(payload, emit)

    def generate_custom(self, payload: dict, emit) -> dict:
        return self._generate(payload, emit)


def main() -> None:
    # Reserve the real stdout for protocol messages; redirect fd 1 to stderr so
    # noisy imports/libraries cannot corrupt JSON Lines.
    proto_fd = os.dup(1)
    proto = os.fdopen(proto_fd, "w", buffering=1, encoding="utf-8")
    os.dup2(2, 1)
    sys.stdout = sys.stderr

    ensure_dirs()

    def send(obj: dict) -> None:
        proto.write(json.dumps(obj, ensure_ascii=False) + "\n")
        proto.flush()

    try:
        from worker.engine import Engine

        fake = os.environ.get("QWEN_TTS_FAKE_ENGINE", "0") == "1"
        engine = FakeEngine() if fake else Engine(MODELS_DIR, DEVICE, THREADS)
        send({"type": "ready", "data": engine.status()})
    except Exception as exc:  # pragma: no cover
        send({"type": "fatal", "error": f"Worker failed to start: {exc}", "traceback": traceback.format_exc()})
        return

    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except Exception:
            continue
        req_id = msg.get("id")
        cmd = msg.get("cmd")
        payload = msg.get("payload") or {}

        def emit(data: dict) -> None:
            send({"type": "progress", "id": req_id, **data})

        try:
            if cmd == "ping":
                data = {"pong": True, "status": engine.status()}
            elif cmd == "status":
                data = engine.status()
            elif cmd == "load_model":
                data = engine.load_model(payload["model_id"])
            elif cmd == "unload_model":
                data = engine.unload_model()
            elif cmd == "generate_clone":
                data = engine.generate_clone(payload, emit)
            elif cmd == "generate_custom":
                data = engine.generate_custom(payload, emit)
            elif cmd == "shutdown":
                send({"type": "result", "id": req_id, "ok": True, "data": {"bye": True}})
                break
            else:
                raise ValueError(f"Unknown command: {cmd}")
            send({"type": "result", "id": req_id, "ok": True, "data": data})
        except Exception as exc:
            tb = traceback.format_exc()
            print(f"[worker] command {cmd} failed: {exc}\n{tb}", file=sys.stderr, flush=True)
            send({"type": "result", "id": req_id, "ok": False, "error": str(exc), "traceback": tb[-4000:]})


if __name__ == "__main__":
    main()
