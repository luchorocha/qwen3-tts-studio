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
        self.stt_model_id: str | None = None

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
            "stt_loaded_model": self.stt_model_id,
        }

    def transcribe(self, payload: dict, emit) -> dict:
        """Deterministic fake transcription: evenly spaced pseudo-words over
        the clip duration, in the requested (or Spanish) language."""
        import soundfile as sf

        self.stt_model_id = payload.get("model_id") or "faster-whisper-small"
        if self.loaded_model is not None:
            self.loaded_model = None
        info = sf.info(str(payload["audio_path"]))
        duration = float(info.frames / info.samplerate) if info.samplerate else 0.0
        vocab = ["esto", "es", "una", "prueba", "de", "transcripción", "automática", "con", "marcas", "de", "tiempo"]
        provided_text = (payload.get("provided_text") or "").strip()
        words: list[dict] = []
        if payload.get("word_timestamps", True):
            if provided_text:
                tokens = provided_text.split()
                span = (duration / len(tokens)) if tokens and duration > 0 else 0.45
                for i, tok in enumerate(tokens):
                    start = i * span
                    words.append({
                        "word": tok,
                        "start": round(start, 3),
                        "end": round(min(start + span * 0.8, duration), 3),
                        "probability": 0.99,
                    })
            else:
                count = max(1, int(duration / 0.45)) if duration > 0 else 1
                for i in range(count):
                    start = i * 0.45
                    words.append({
                        "word": vocab[i % len(vocab)],
                        "start": round(start, 3),
                        "end": round(min(start + 0.35, duration), 3),
                        "probability": 0.99,
                    })
        segments: list[dict] = []
        for i in range(0, len(words), 4):
            chunk = words[i:i + 4]
            segments.append({
                "start": chunk[0]["start"],
                "end": chunk[-1]["end"],
                "text": " ".join(w["word"] for w in chunk),
                "words": chunk,
            })
        emit({"stage": "transcribing", "progress": 0.5})
        time.sleep(0.05)
        emit({"stage": "done", "progress": 1.0})
        return {
            "text": provided_text or (" ".join(w["word"] for w in words) if words else " ".join(vocab[:4])),
            "alignment_mode": "forced" if provided_text else "recognition",
            "provided_text": provided_text or None,
            "language": payload.get("language") or "es",
            "language_probability": 0.99,
            "duration_sec": round(duration, 3),
            "segments": segments,
            "model_id": self.stt_model_id,
            "already_loaded": False,
            "load_ms": 0.0,
            "transcribe_ms": 50.0,
            "peak_rss_mb": 0.0,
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
        stt_engine = None
        if not fake:
            from worker.stt import STTEngine

            stt_engine = STTEngine(MODELS_DIR, THREADS)
        send({"type": "ready", "data": {**engine.status(), "stt_loaded_model": None}})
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

        def status_with_stt() -> dict:
            data = engine.status()
            current_stt = (
                stt_engine.model_id if stt_engine is not None
                else getattr(engine, "stt_model_id", None)
            )
            return {**data, "stt_loaded_model": current_stt}

        try:
            if cmd == "ping":
                data = {"pong": True, "status": status_with_stt()}
            elif cmd == "status":
                data = status_with_stt()
            elif cmd == "load_model":
                # Loading a TTS model frees the STT model (one heavy family
                # in RAM at a time), and vice versa in `transcribe` below.
                if stt_engine is not None:
                    stt_engine.unload()
                data = engine.load_model(payload["model_id"])
            elif cmd == "unload_model":
                data = engine.unload_model()
            elif cmd == "transcribe":
                # Free the TTS model first so RAM never holds both families;
                # the next generation reloads its model on demand.
                engine.unload_model()
                if fake:
                    data = engine.transcribe(payload, emit)
                else:
                    data = stt_engine.transcribe(payload, emit)
                data["stt_loaded_model"] = data.get("model_id")
            elif cmd == "unload_stt_model":
                data = stt_engine.unload() if stt_engine is not None else {"stt_loaded_model": None, "ok": True}
                if fake:
                    engine.stt_model_id = None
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
