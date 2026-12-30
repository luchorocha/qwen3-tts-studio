"""Isolated faster-whisper speech-to-text engine (worker subprocess only).

Runs alongside the TTS engine in the same worker process: by design only
one heavy model family is in RAM at a time — `worker/main.py` unloads the
TTS model before a transcription and the next TTS job reloads on demand.
Audio arrives as a mono 16 kHz WAV path (decoded by the API process with
FFmpeg) and is handed to CTranslate2 as a float32 array, so PyAV version
quirks in faster-whisper's own file decoding never affect this path.
"""
from __future__ import annotations

import difflib
import gc
import re
import time
import unicodedata
from pathlib import Path
from typing import Any, Callable

from app.config import DEFAULT_STT_MODEL, STT_MODEL_REGISTRY

try:  # worker package context (`python -m worker.main`)
    from .engine import peak_rss_mb
except Exception:  # pragma: no cover - direct module execution fallback
    from worker.engine import peak_rss_mb  # type: ignore

Emit = Callable[[dict[str, Any]], None]


def normalize_token(token: str) -> str:
    """Loose form for matching supplied words against recognized words:
    lowercase, accents stripped, punctuation trimmed from the edges.
    Internal characters (including CJK) are kept."""
    decomposed = unicodedata.normalize("NFKD", token.lower())
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    cleaned = re.sub(r"^[^\w]+|[^\w]+$", "", stripped, flags=re.UNICODE)
    return cleaned or stripped.strip()


def align_words_to_transcript(
    provided_text: str,
    recognized_segments: list[dict[str, Any]],
    duration_sec: float,
    language: str | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Forced-align supplied words onto recognized word timestamps.

    Recognized words (with Whisper DTW times) are sequence-aligned to the
    supplied transcript at the word level. Matched/substituted supplied
    words inherit the recognized word's time span; supplied words without
    a counterpart are interpolated between their mapped neighbours in
    proportion to character length. Returns (segments, flat_words) in the
    same shape as free recognition, but with `text`/words taken verbatim
    from the supplied transcript.
    """
    provided_tokens = (provided_text or "").split()
    recognized: list[dict[str, Any]] = []
    for seg_idx, seg in enumerate(recognized_segments):
        for w in seg.get("words") or []:
            recognized.append({**w, "_seg": seg_idx})

    provided_norm = [normalize_token(t) for t in provided_tokens]
    recognized_norm = [normalize_token(w["word"]) for w in recognized]

    # mapping: provided index -> recognized index (or None when interpolated)
    mapping: dict[int, int | None] = {}
    matcher = difflib.SequenceMatcher(a=provided_norm, b=recognized_norm, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                mapping[i1 + k] = j1 + k
        elif tag == "replace":
            paired = min(i2 - i1, j2 - j1)
            for k in range(paired):
                mapping[i1 + k] = j1 + k
            for k in range(paired, i2 - i1):
                mapping[i1 + k] = None
        elif tag == "delete":
            for k in range(i1, i2):
                mapping[k] = None
        # "insert" = recognized-only words: skipped.

    # Resolve times: mapped words copy their span; runs of unmapped words
    # are distributed over the gap between neighbouring mapped spans
    # (or the file edges) proportionally to character length.
    times: list[tuple[float, float]] = [(0.0, 0.0)] * len(provided_tokens)
    probs: list[float | None] = [None] * len(provided_tokens)
    seg_of: list[int | None] = [None] * len(provided_tokens)
    for idx, rec_idx in mapping.items():
        if rec_idx is not None:
            w = recognized[rec_idx]
            times[idx] = (float(w["start"]), float(w["end"]))
            probs[idx] = w.get("probability")
            seg_of[idx] = w.get("_seg")

    total_end = float(duration_sec) if duration_sec else (
        float(recognized[-1]["end"]) if recognized else 0.0
    )
    idx = 0
    n = len(provided_tokens)
    while idx < n:
        if mapping.get(idx) is not None:
            idx += 1
            continue
        run_start = idx
        while idx < n and mapping.get(idx) is None:
            idx += 1
        run = list(range(run_start, idx))
        gap_start = times[run_start - 1][1] if run_start > 0 else 0.0
        gap_end = times[idx][0] if idx < n else total_end
        if gap_end < gap_start:
            gap_end = gap_start
        weights = [max(1, len(provided_tokens[k])) for k in run]
        total_weight = sum(weights) or 1
        cursor = gap_start
        for k, weight in zip(run, weights):
            span = (gap_end - gap_start) * (weight / total_weight)
            times[k] = (round(cursor, 3), round(cursor + span, 3))
            cursor += span

    # Segment assignment for interpolated words: next mapped word's segment,
    # else previous, else 0. Visit backwards to propagate "next".
    next_seg: int | None = None
    for idx in range(n - 1, -1, -1):
        if seg_of[idx] is None:
            seg_of[idx] = next_seg
        else:
            next_seg = seg_of[idx]
    prev_seg: int | None = None
    for idx in range(n):
        if seg_of[idx] is None:
            seg_of[idx] = prev_seg
        else:
            prev_seg = seg_of[idx]

    joiner = "" if (language or "").lower() in ("zh", "ja", "yue") else " "
    flat_words: list[dict[str, Any]] = []
    grouped: dict[int, list[dict[str, Any]]] = {}
    for idx, token in enumerate(provided_tokens):
        word = {
            "word": token,
            "start": round(float(times[idx][0]), 3),
            "end": round(float(times[idx][1]), 3),
            "probability": probs[idx],
        }
        flat_words.append(word)
        grouped.setdefault(int(seg_of[idx] or 0), []).append(word)

    segments: list[dict[str, Any]] = []
    for seg_idx in sorted(grouped):
        words = grouped[seg_idx]
        segments.append({
            "start": words[0]["start"],
            "end": words[-1]["end"],
            "text": joiner.join(w["word"] for w in words),
            "words": words,
        })
    return segments, flat_words


class STTEngine:
    def __init__(self, models_dir: Path, threads: int = 8):
        self.models_dir = Path(models_dir)
        self.threads = int(threads)
        self.model = None
        self.model_id: str | None = None
        self.load_ms = 0.0

    def unload(self) -> dict[str, Any]:
        if self.model is not None:
            self.model = None
            self.model_id = None
            gc.collect()
            try:  # return freed heap arenas to the OS, like Engine.unload_model
                import ctypes

                ctypes.CDLL("libc.so.6").malloc_trim(0)
            except Exception:
                pass
            gc.collect()
        return {"stt_loaded_model": None, "ok": True}

    def load(self, model_id: str) -> dict[str, Any]:
        if self.model is not None and self.model_id == model_id:
            return {
                "model_id": model_id,
                "already_loaded": True,
                "load_ms": 0.0,
                "peak_rss_mb": peak_rss_mb(),
            }
        meta = STT_MODEL_REGISTRY.get(model_id)
        if not meta:
            raise ValueError(f"Unknown STT model id: {model_id}")
        self.unload()
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise RuntimeError(
                "The faster-whisper engine package is not installed. "
                "Run scripts/install.sh (or install faster-whisper, ctranslate2 and av) and restart the app."
            ) from exc
        model_path = self.models_dir / meta["dir_name"]
        if not (model_path / "config.json").is_file() or not (model_path / "model.bin").is_file():
            raise RuntimeError(
                f"STT model {model_id} is not installed at {model_path}. "
                f"Run: scripts/download_models.py --models {model_id}"
            )
        started = time.perf_counter()
        self.model = WhisperModel(
            str(model_path),
            device="cpu",
            compute_type="int8",
            cpu_threads=self.threads,
        )
        self.load_ms = (time.perf_counter() - started) * 1000.0
        self.model_id = model_id
        return {
            "model_id": model_id,
            "already_loaded": False,
            "load_ms": round(self.load_ms, 1),
            "peak_rss_mb": peak_rss_mb(),
        }

    def transcribe(self, payload: dict[str, Any], emit: Emit) -> dict[str, Any]:
        model_id = payload.get("model_id") or DEFAULT_STT_MODEL
        emit({"stage": "loading_stt_model", "progress": 0.02})
        load_info = self.load(model_id)

        import soundfile as sf

        audio_path = str(payload["audio_path"])
        audio, sample_rate = sf.read(audio_path, dtype="float32", always_2d=False)
        if sample_rate != 16000:
            raise RuntimeError(f"Expected 16 kHz audio for transcription, got {sample_rate} Hz")
        duration = float(len(audio) / sample_rate) if sample_rate else 0.0

        emit({"stage": "transcribing", "progress": 0.05})
        started = time.perf_counter()
        segments_iter, info = self.model.transcribe(
            audio,
            language=payload.get("language") or None,
            task="transcribe",
            beam_size=int(payload.get("beam_size") or 5),
            word_timestamps=bool(payload.get("word_timestamps", True)),
            vad_filter=bool(payload.get("vad_filter", True)),
            condition_on_previous_text=False,
        )
        raw_texts: list[str] = []
        segments: list[dict[str, Any]] = []
        for seg in segments_iter:
            raw_texts.append(seg.text or "")
            words = [
                {
                    "word": (w.word or "").strip(),
                    "start": round(float(w.start), 3),
                    "end": round(float(w.end), 3),
                    "probability": round(float(w.probability), 4) if w.probability is not None else None,
                }
                for w in (seg.words or [])
            ]
            segments.append({
                "start": round(float(seg.start), 3),
                "end": round(float(seg.end), 3),
                "text": (seg.text or "").strip(),
                "words": words,
            })
            if duration > 0:
                emit({
                    "stage": "transcribing",
                    "progress": round(min(0.99, max(0.05, float(seg.end) / duration)), 4),
                })
        transcribe_ms = (time.perf_counter() - started) * 1000.0
        emit({"stage": "done", "progress": 1.0})

        provided_text = (payload.get("provided_text") or "").strip()
        text = "".join(raw_texts).strip()
        alignment_mode = "recognition"
        if provided_text:
            # Forced alignment: keep Whisper's acoustic timings, but the
            # words/timestamps returned are those of the supplied original
            # transcript. Recognition above used the requested language (or
            # auto-detect); alignment matching is accent/punctuation-loose.
            aligned_segments, _flat = align_words_to_transcript(
                provided_text,
                segments,
                float(info.duration),
                language=payload.get("language") or info.language,
            )
            segments = aligned_segments
            text = provided_text
            alignment_mode = "forced"
        return {
            "text": text,
            "alignment_mode": alignment_mode,
            "provided_text": provided_text or None,
            "language": info.language,
            "language_probability": round(float(info.language_probability), 4),
            "duration_sec": round(float(info.duration), 3),
            "segments": segments,
            "model_id": self.model_id,
            "already_loaded": load_info.get("already_loaded", False),
            "load_ms": round(load_info.get("load_ms", 0.0), 1),
            "transcribe_ms": round(transcribe_ms, 1),
            "peak_rss_mb": peak_rss_mb(),
        }
