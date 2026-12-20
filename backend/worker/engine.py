"""Isolated Qwen3-TTS inference engine.

This module is only imported inside the worker subprocess. The API process
never imports torch or qwen_tts.
"""
from __future__ import annotations

import gc
import hashlib
import sys
import time
from collections import OrderedDict
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable

from app.config import MODEL_REGISTRY

Emit = Callable[[dict[str, Any]], None]

GEN_PARAM_KEYS = [
    "do_sample", "temperature", "top_k", "top_p", "repetition_penalty", "max_new_tokens",
    "subtalker_dosample", "subtalker_temperature", "subtalker_top_k", "subtalker_top_p",
]


def peak_rss_mb() -> float:
    try:
        with open("/proc/self/status", "r", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("VmHWM:"):
                    return round(int(line.split()[1]) / 1024.0, 1)
    except Exception:
        pass
    return 0.0


def current_rss_mb() -> float:
    try:
        with open("/proc/self/status", "r", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("VmRSS:"):
                    return round(int(line.split()[1]) / 1024.0, 1)
    except Exception:
        pass
    return 0.0


class Engine:
    def __init__(self, models_dir: Path, device_req: str = "cpu", threads: int = 8):
        self.models_dir = Path(models_dir)
        self.device_req = (device_req or "cpu").lower()
        self.threads = int(threads)
        self.torch = None
        self.sf = None
        self.model = None
        self.model_id: str | None = None
        self.backend: str | None = None  # backend of the loaded model
        self.device = "cpu"
        self.dtype_name = "float32"
        self.load_ms = 0.0
        self.prompt_cache: "OrderedDict[str, Any]" = OrderedDict()
        self.warning: str | None = None
        self.runtime_ready = False

    # ------------------------------------------------------------------ setup
    def _ensure_runtime(self) -> None:
        if self.runtime_ready:
            return
        import torch
        import soundfile as sf

        torch.set_num_threads(self.threads)
        try:
            torch.set_num_interop_threads(1)
        except Exception:
            pass
        self.torch = torch
        self.sf = sf
        self.runtime_ready = True

    def _resolve_device(self) -> tuple[str, str]:
        torch = self.torch
        req = self.device_req
        if req in ("cuda", "rocm", "gpu", "auto"):
            if torch.cuda.is_available():
                try:
                    # Smoke-test a matmul to reject unsupported kernels (e.g. gfx90c).
                    a = torch.randn(256, 256, device="cuda", dtype=torch.float16)
                    _ = a @ a
                    torch.cuda.synchronize()
                    return "cuda:0", "bfloat16"
                except Exception as exc:
                    self.warning = f"GPU requested but failed smoke test ({exc}); falling back to CPU."
                    try:
                        torch.cuda.empty_cache()
                    except Exception:
                        pass
            else:
                self.warning = "GPU requested but no compatible PyTorch GPU device; using CPU."
        return "cpu", "float32"

    def _device_arg(self) -> str:
        return "cuda:0" if self.device.startswith("cuda") else "cpu"

    def status(self) -> dict[str, Any]:
        info = {
            "loaded_model": self.model_id,
            "backend": self.backend,
            "device": self.device,
            "dtype": self.dtype_name,
            "threads": self.threads,
            "models_dir": str(self.models_dir),
            "rss_mb": current_rss_mb(),
            "peak_rss_mb": peak_rss_mb(),
            "warning": self.warning,
            "runtime_ready": self.runtime_ready,
        }
        if self.runtime_ready and self.torch is not None:
            torch = self.torch
            info["torch_version"] = torch.__version__
            info["hip_version"] = getattr(torch.version, "hip", None)
            info["cpu_threads"] = torch.get_num_threads()
            try:
                info["cuda_available"] = bool(torch.cuda.is_available())
            except Exception:
                info["cuda_available"] = False
            if info["cuda_available"]:
                try:
                    info["gpu_name"] = torch.cuda.get_device_name(0)
                    info["gpu_mem_allocated_mb"] = round(torch.cuda.memory_allocated() / 1e6, 1)
                    info["gpu_mem_reserved_mb"] = round(torch.cuda.memory_reserved() / 1e6, 1)
                except Exception:
                    pass
        return info

    def unload_model(self) -> dict[str, Any]:
        if self.model is not None:
            self.model = None
            self.model_id = None
            self.backend = None
            self.prompt_cache.clear()
            if self.runtime_ready:
                gc.collect()
                if self.torch is not None:
                    try:
                        if self.torch.cuda.is_available():
                            self.torch.cuda.empty_cache()
                    except Exception:
                        pass
                # Return freed glibc heap arenas to the OS so switching models
                # does not stack their memory footprints.
                try:
                    import ctypes

                    ctypes.CDLL("libc.so.6").malloc_trim(0)
                except Exception:
                    pass
                gc.collect()
        return self.status()

    def load_model(self, model_id: str) -> dict[str, Any]:
        if self.model is not None and self.model_id == model_id:
            return {
                "model_id": model_id,
                "already_loaded": True,
                "load_ms": 0.0,
                "backend": self.backend,
                "device": self.device,
                "dtype": self.dtype_name,
                "peak_rss_mb": peak_rss_mb(),
                "rss_mb": current_rss_mb(),
                "torch_version": self.torch.__version__ if self.torch is not None else None,
            }
        meta = MODEL_REGISTRY.get(model_id)
        if not meta:
            raise ValueError(f"Unknown model id: {model_id}")
        model_path = self.models_dir / meta["dir_name"]
        if not (model_path / "config.json").is_file() or not (model_path / "model.safetensors").is_file():
            raise RuntimeError(
                f"Model {model_id} is not installed at {model_path}. "
                f"Run: scripts/download_models.py --models {model_id}"
            )
        self._ensure_runtime()
        torch = self.torch
        if self.model is not None:
            self.unload_model()
        if not self.device or self.device == "cpu":
            self.device, self.dtype_name = self._resolve_device()
        backend = meta.get("backend", "qwen3_tts")
        if backend == "voxcpm":
            return self._load_voxcpm(model_id, model_path)
        dtype = torch.bfloat16 if self.dtype_name == "bfloat16" else torch.float32
        from qwen_tts import Qwen3TTSModel

        t0 = time.perf_counter()
        model = Qwen3TTSModel.from_pretrained(
            str(model_path),
            device_map=self._device_arg(),
            dtype=dtype,
            attn_implementation="sdpa",
        )
        self.load_ms = (time.perf_counter() - t0) * 1000.0
        self.model = model
        self.model_id = model_id
        self.backend = "qwen3_tts"
        self.prompt_cache.clear()
        gc.collect()
        return {
            "model_id": model_id,
            "already_loaded": False,
            "load_ms": round(self.load_ms, 1),
            "backend": "qwen3_tts",
            "device": self.device,
            "dtype": self.dtype_name,
            "peak_rss_mb": peak_rss_mb(),
            "rss_mb": current_rss_mb(),
            "torch_version": self.torch.__version__ if self.torch is not None else None,
        }

    # ------------------------------------------------------- voxcpm backend
    @staticmethod
    def _set_voxcpm_dtype(model_path: Path, dtype: str) -> None:
        """Force the VoxCPM2 config dtype for the runtime device (idempotent).

        The checkpoint ships as bfloat16, which this CPU only emulates (slow
        and numerically shaky). CPU runs rewrite config.json to float32 once;
        GPU runs restore bfloat16 so VRAM stays inside budget.
        """
        import json

        cfg_path = model_path / "config.json"
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 - let from_pretrained report the real error
            return
        if str(cfg.get("dtype", "")).lower() == dtype:
            return
        cfg["dtype"] = dtype
        if dtype == "float32":
            cfg["device"] = "cpu"
        try:
            cfg_path.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
        except OSError as exc:  # read-only model dir: keep the shipped dtype
            print(f"[engine] could not set VoxCPM2 dtype in {cfg_path}: {exc}", file=sys.stderr)

    def _load_voxcpm(self, model_id: str, model_path: Path) -> dict[str, Any]:
        from voxcpm import VoxCPM

        use_cuda = self.device.startswith("cuda")
        self._set_voxcpm_dtype(model_path, "bfloat16" if use_cuda else "float32")
        t0 = time.perf_counter()
        model = VoxCPM.from_pretrained(
            str(model_path),
            load_denoiser=False,
            # torch.compile optimization is CUDA-only; always run the plain path.
            optimize=False,
            local_files_only=True,
            device=self._device_arg(),
        )
        self.load_ms = (time.perf_counter() - t0) * 1000.0
        self.model = model
        self.model_id = model_id
        self.backend = "voxcpm"
        self.dtype_name = "bfloat16" if use_cuda else "float32"
        self.prompt_cache.clear()
        gc.collect()
        return {
            "model_id": model_id,
            "already_loaded": False,
            "load_ms": round(self.load_ms, 1),
            "device": self.device,
            "dtype": self.dtype_name,
            "peak_rss_mb": peak_rss_mb(),
            "rss_mb": current_rss_mb(),
            "torch_version": self.torch.__version__ if self.torch is not None else None,
            "backend": "voxcpm",
        }

    @staticmethod
    def _voxcpm_style_prefix(payload: dict) -> str:
        """Build the `(style)` prefix VoxCPM2 uses for emotion/delivery control."""
        emotion = (payload.get("emotion") or "").strip()
        delivery = (payload.get("delivery") or "").strip()
        if not emotion and not delivery:
            return ""
        from app.directions import describe_delivery, describe_emotion

        parts = [p for p in (describe_emotion(emotion), describe_delivery(delivery)) if p]
        style = ", ".join(parts).strip()
        return style[:200]

    def _voxcpm_progress(self, emit: Emit, text: str):
        """Coarse progress while VoxCPM2 blocks inside generate().

        VoxCPM2 exposes no token-level hook, so we ramp progress smoothly
        toward an estimate derived from text length and the measured CPU RTF.
        """
        import threading

        estimate = max(10.0, 0.85 * len(text))
        stop = threading.Event()

        def tick() -> None:
            started = time.perf_counter()
            while not stop.wait(1.0):
                elapsed = time.perf_counter() - started
                frac = 1.0 - pow(2.718281828, -elapsed / estimate)
                emit({
                    "stage": "generating",
                    "progress": round(min(0.92, 0.10 + 0.82 * frac), 4),
                    "tokens": 0,
                })

        thread = threading.Thread(target=tick, name="voxcpm-progress", daemon=True)
        thread.start()
        return stop

    def _generate_voxcpm(self, payload: dict, emit: Emit) -> dict:
        import numpy as np

        start = time.perf_counter()
        model_id = payload["model_id"]
        emit({"stage": "loading_model" if self.model_id != model_id else "preparing", "progress": 0.02, "tokens": 0})
        load_info = self.load_model(model_id)
        load_ms = 0.0 if load_info.get("already_loaded") else load_info.get("load_ms", 0.0)
        model = self.model
        torch = self.torch
        assert model is not None and torch is not None

        ref_path = Path(payload["ref_path"])
        if not ref_path.is_file():
            raise FileNotFoundError(f"Reference audio not found: {ref_path}")
        ref_text = (payload.get("ref_text") or "").strip()

        emit({"stage": "preparing_voice", "progress": 0.06, "tokens": 0})
        params = payload.get("params") or {}
        seed = payload.get("seed")
        if seed is None:
            seed = params.get("seed")
        if seed is not None:
            torch.manual_seed(int(seed))
            np.random.seed(int(seed) % (2**32))

        style = self._voxcpm_style_prefix(payload)
        text = payload["text"]
        if style:
            text = f"({style}){text}"

        # Ultimate cloning (reference + transcript) when we have the reference
        # transcript; otherwise reference-only isolation.
        kwargs: dict[str, Any] = {
            "reference_wav_path": str(ref_path),
            "cfg_value": float(params.get("cfg_value", 2.0)),
            "inference_timesteps": int(params.get("inference_timesteps", 10)),
            "retry_badcase": False,
        }
        if ref_text:
            kwargs["prompt_wav_path"] = str(ref_path)
            kwargs["prompt_text"] = ref_text
            clone_mode = "ultimate"
        else:
            clone_mode = "reference_only"

        emit({"stage": "generating", "progress": 0.10, "tokens": 0})
        stop = self._voxcpm_progress(emit, text)
        t_gen = time.perf_counter()
        try:
            wav = model.generate(text=text, **kwargs)
        finally:
            stop.set()
        gen_ms = (time.perf_counter() - t_gen) * 1000.0

        if hasattr(wav, "detach"):
            wav = wav.detach().cpu().numpy()
        wav = np.asarray(wav, dtype=np.float32).reshape(-1)
        sr = int(model.tts_model.sample_rate)
        emit({"stage": "decoding", "progress": 0.96, "tokens": 0})

        out_path = Path(payload["output_path"])
        out_path.parent.mkdir(parents=True, exist_ok=True)
        self.sf.write(str(out_path), wav, sr, subtype="PCM_16")
        duration = float(len(wav) / sr)
        total_ms = (time.perf_counter() - start) * 1000.0
        return {
            "audio_path": str(out_path),
            "sample_rate": sr,
            "duration_sec": round(duration, 3),
            "tokens": 0,
            "load_ms": round(load_ms, 1),
            "prompt_ms": 0.0,
            "talker_ms": round(gen_ms, 1),
            "decode_ms": 0.0,
            "total_ms": round(total_ms, 1),
            "generation_ms": round(gen_ms, 1),
            "rtf": round((gen_ms / 1000.0) / duration, 2) if duration > 0 else None,
            "peak_rss_mb": peak_rss_mb(),
            "rss_mb": current_rss_mb(),
            "prompt_cache_hit": False,
            "model_id": self.model_id,
            "backend": "voxcpm",
            "clone_mode": clone_mode,
            "style_prefix": style or None,
            "device": self.device,
            "threads": self.threads,
        }

    # --------------------------------------------------------------- prompt cache
    def _file_sha(self, path: Path) -> str:
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()

    def _get_clone_prompt(self, model, payload: dict, cache_key: str):
        if cache_key in self.prompt_cache:
            item = self.prompt_cache.pop(cache_key)
            self.prompt_cache[cache_key] = item
            return item, True
        item = model.create_voice_clone_prompt(
            ref_audio=payload["ref_path"],
            ref_text=None if payload.get("x_vector_only") else (payload.get("ref_text") or ""),
            x_vector_only_mode=bool(payload.get("x_vector_only", False)),
        )
        self.prompt_cache[cache_key] = item
        while len(self.prompt_cache) > 8:
            self.prompt_cache.popitem(last=False)
        return item, False

    # --------------------------------------------------------------- progress hook
    @contextmanager
    def _progress_hook(self, model, emit: Emit, max_new_tokens: int):
        from transformers import StoppingCriteria, StoppingCriteriaList

        timing = {"tokens": 0, "talker_ms": 0.0, "decode_ms": 0.0, "last_emit": 0.0}
        orig_talker_generate = model.model.talker.generate
        orig_decode = model.model.speech_tokenizer.decode

        class ProgressCriteria(StoppingCriteria):
            def __call__(self, input_ids, scores, **kwargs):  # type: ignore[override]
                timing["tokens"] += 1
                now = time.perf_counter()
                if timing["tokens"] <= 2 or timing["tokens"] % 2 == 0 or now - timing["last_emit"] >= 0.25:
                    timing["last_emit"] = now
                    frac = min(1.0, timing["tokens"] / max(1, max_new_tokens))
                    emit({
                        "stage": "generating",
                        "progress": round(0.10 + 0.84 * frac, 4),
                        "tokens": timing["tokens"],
                    })
                return False

        def wrapped_talker_generate(*args, **kwargs):
            kwargs["stopping_criteria"] = StoppingCriteriaList([ProgressCriteria()])
            t0 = time.perf_counter()
            result = orig_talker_generate(*args, **kwargs)
            timing["talker_ms"] = (time.perf_counter() - t0) * 1000.0
            return result

        def wrapped_decode(*args, **kwargs):
            emit({"stage": "decoding", "progress": 0.96, "tokens": timing["tokens"]})
            t0 = time.perf_counter()
            result = orig_decode(*args, **kwargs)
            timing["decode_ms"] = (time.perf_counter() - t0) * 1000.0
            return result

        model.model.talker.generate = wrapped_talker_generate
        model.model.speech_tokenizer.decode = wrapped_decode
        try:
            yield timing
        finally:
            model.model.talker.generate = orig_talker_generate
            model.model.speech_tokenizer.decode = orig_decode

    # --------------------------------------------------------------- generation
    def _gen_kwargs(self, params: dict) -> dict:
        out = {}
        for key in GEN_PARAM_KEYS:
            if key in params and params[key] is not None:
                out[key] = params[key]
        return out

    def _finish(self, payload: dict, wav, sr: int, timing: dict, prompt_ms: float, load_ms: float, start: float, cache_hit: bool) -> dict:
        out_path = Path(payload["output_path"])
        out_path.parent.mkdir(parents=True, exist_ok=True)
        self.sf.write(str(out_path), wav, sr, subtype="PCM_16")
        duration = float(len(wav) / sr)
        total_ms = (time.perf_counter() - start) * 1000.0
        gen_ms = prompt_ms + timing["talker_ms"] + timing["decode_ms"]
        return {
            "audio_path": str(out_path),
            "sample_rate": sr,
            "duration_sec": round(duration, 3),
            "tokens": timing["tokens"],
            "load_ms": round(load_ms, 1),
            "prompt_ms": round(prompt_ms, 1),
            "talker_ms": round(timing["talker_ms"], 1),
            "decode_ms": round(timing["decode_ms"], 1),
            "total_ms": round(total_ms, 1),
            "generation_ms": round(gen_ms, 1),
            "rtf": round((gen_ms / 1000.0) / duration, 2) if duration > 0 else None,
            "peak_rss_mb": peak_rss_mb(),
            "rss_mb": current_rss_mb(),
            "prompt_cache_hit": cache_hit,
            "model_id": self.model_id,
            "backend": self.backend,
            "device": self.device,
            "threads": self.threads,
        }

    def generate_clone(self, payload: dict, emit: Emit) -> dict:
        meta = MODEL_REGISTRY.get(payload.get("model_id", "")) or {}
        if meta.get("backend") == "voxcpm":
            return self._generate_voxcpm(payload, emit)
        start = time.perf_counter()
        model_id = payload["model_id"]
        emit({"stage": "loading_model" if self.model_id != model_id else "preparing", "progress": 0.02, "tokens": 0})
        load_info = self.load_model(model_id)
        load_ms = 0.0 if load_info.get("already_loaded") else load_info.get("load_ms", 0.0)
        model = self.model
        torch = self.torch
        assert model is not None and torch is not None
        ref_path = Path(payload["ref_path"])
        if not ref_path.is_file():
            raise FileNotFoundError(f"Reference audio not found: {ref_path}")
        key = "|".join([
            model_id, str(ref_path), self._file_sha(ref_path),
            str(payload.get("ref_text") or ""), str(bool(payload.get("x_vector_only", False))),
        ])
        emit({"stage": "preparing_voice", "progress": 0.05, "tokens": 0})
        t_prompt = time.perf_counter()
        prompt, cache_hit = self._get_clone_prompt(model, payload, key)
        prompt_ms = (time.perf_counter() - t_prompt) * 1000.0
        params = payload.get("params") or {}
        seed = payload.get("seed")
        if seed is None:
            seed = params.get("seed")
        if seed is not None:
            torch.manual_seed(int(seed))
            if torch.cuda.is_available():
                torch.cuda.manual_seed_all(int(seed))
        gen_kwargs = self._gen_kwargs(params)
        max_new_tokens = int(gen_kwargs.get("max_new_tokens", 1024))
        emit({"stage": "generating", "progress": 0.08, "tokens": 0})
        with self._progress_hook(model, emit, max_new_tokens) as timing:
            wavs, sr = model.generate_voice_clone(
                text=payload["text"],
                language=payload.get("language", "Spanish"),
                voice_clone_prompt=prompt,
                **gen_kwargs,
            )
        return self._finish(payload, wavs[0], int(sr), timing, prompt_ms, load_ms, start, cache_hit)

    def generate_custom(self, payload: dict, emit: Emit) -> dict:
        meta = MODEL_REGISTRY.get(payload.get("model_id", "")) or {}
        if meta.get("backend", "qwen3_tts") != "qwen3_tts":
            raise ValueError(
                f"Model {payload.get('model_id')} does not support preset-speaker generation "
                "(only Qwen3-TTS CustomVoice does)."
            )
        start = time.perf_counter()
        model_id = payload["model_id"]
        emit({"stage": "loading_model" if self.model_id != model_id else "preparing", "progress": 0.02, "tokens": 0})
        load_info = self.load_model(model_id)
        load_ms = 0.0 if load_info.get("already_loaded") else load_info.get("load_ms", 0.0)
        model = self.model
        torch = self.torch
        assert model is not None and torch is not None
        params = payload.get("params") or {}
        seed = payload.get("seed")
        if seed is None:
            seed = params.get("seed")
        if seed is not None:
            torch.manual_seed(int(seed))
            if torch.cuda.is_available():
                torch.cuda.manual_seed_all(int(seed))
        gen_kwargs = self._gen_kwargs(params)
        max_new_tokens = int(gen_kwargs.get("max_new_tokens", 1024))
        instruction = payload.get("instruction") or ""
        emit({"stage": "generating", "progress": 0.08, "tokens": 0})
        with self._progress_hook(model, emit, max_new_tokens) as timing:
            wavs, sr = model.generate_custom_voice(
                text=payload["text"],
                speaker=payload["preset_speaker"],
                language=payload.get("language", "Spanish"),
                instruct=instruction or None,
                **gen_kwargs,
            )
        return self._finish(payload, wavs[0], int(sr), timing, 0.0, load_ms, start, False)
