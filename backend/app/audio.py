"""Audio processing helpers (FFmpeg + soundfile/numpy)."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import soundfile as sf

from .config import MAX_REFERENCE_SECONDS

SAMPLE_RATE = 24000
FFMPEG_TIMEOUT_SEC = 120


class AudioError(Exception):
    pass


def _run_ffmpeg(cmd: list[str], action: str, timeout: float = FFMPEG_TIMEOUT_SEC) -> subprocess.CompletedProcess[str]:
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout
        )
    except subprocess.TimeoutExpired as exc:
        raise AudioError(
            f"FFmpeg timed out after {timeout:g}s while trying to {action}"
        ) from exc
    if proc.returncode != 0:
        raise AudioError(f"FFmpeg could not {action}: {proc.stderr.strip()[:400]}")
    return proc


def safe_filename(name: str, fallback: str = "audio") -> str:
    stem = Path(name or "").stem
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._-")
    return (stem or fallback)[:80]


def normalize_reference(src: Path, dst: Path) -> tuple[float, int]:
    """Convert any uploaded recording to mono 24 kHz PCM16 WAV via FFmpeg.

    Output is clamped just past the upload duration limit so oversized files
    are rejected after a bounded conversion instead of being fully decoded.
    """
    dst.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(src),
        "-t", str(MAX_REFERENCE_SECONDS + 5),
        "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE),
        "-c:a", "pcm_s16le", str(dst),
    ]
    try:
        _run_ffmpeg(cmd, "decode the audio file")
    except AudioError:
        dst.unlink(missing_ok=True)
        raise
    if not dst.exists():
        raise AudioError("FFmpeg did not produce output audio")
    try:
        info = sf.info(str(dst))
    except Exception as exc:  # pragma: no cover - defensive
        raise AudioError(f"Could not read normalized audio: {exc}") from exc
    if info.frames <= 0:
        raise AudioError("Audio file is empty")
    return float(info.frames / info.samplerate), int(info.samplerate)


def decode_to_wav16k(src: Path, dst: Path) -> tuple[float, int]:
    """Decode any audio file to mono 16 kHz PCM16 WAV (Whisper's native rate).

    Used for uploads of arbitrary length (transcription), unlike
    `normalize_reference` which clamps to the 120 s reference limit. The
    caller enforces the transcription duration cap after probing `dst`.
    The worker consumes this WAV as a float32 array, so no PyAV decoding is
    involved on the inference side.
    """
    dst.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(src),
        "-vn", "-ac", "1", "-ar", "16000",
        "-c:a", "pcm_s16le", str(dst),
    ]
    try:
        _run_ffmpeg(cmd, "decode the audio for transcription", timeout=600)
    except AudioError:
        dst.unlink(missing_ok=True)
        raise
    if not dst.exists():
        raise AudioError("FFmpeg did not produce output audio")
    try:
        info = sf.info(str(dst))
    except Exception as exc:
        dst.unlink(missing_ok=True)
        raise AudioError(f"Could not read decoded audio: {exc}") from exc
    if info.frames <= 0:
        dst.unlink(missing_ok=True)
        raise AudioError("Audio file is empty")
    return float(info.frames / info.samplerate), int(info.samplerate)


def wav_duration(path: Path) -> float:
    info = sf.info(str(path))
    return float(info.frames / info.samplerate)


def read_mono(path: Path, target_sr: int = SAMPLE_RATE) -> tuple[np.ndarray, int]:
    data, sr = sf.read(str(path), dtype="float32", always_2d=False)
    if data.ndim > 1:
        data = data.mean(axis=1)
    if sr != target_sr:
        # Resample with FFmpeg via a temporary file to avoid extra Python deps.
        tmp = path.with_suffix(".resample.wav")
        cmd = [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(path),
            "-ac", "1", "-ar", str(target_sr), "-c:a", "pcm_f32le", str(tmp),
        ]
        try:
            _run_ffmpeg(cmd, "resample the audio")
        except AudioError:
            tmp.unlink(missing_ok=True)
            raise
        data, sr = sf.read(str(tmp), dtype="float32", always_2d=False)
        tmp.unlink(missing_ok=True)
    return np.asarray(data, dtype=np.float32), int(target_sr)


def concat_with_silence(wav_paths: list[Path], silence_sec: float, out_path: Path, target_sr: int = SAMPLE_RATE) -> float:
    if not wav_paths:
        raise AudioError("No audio files to combine")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    silence_samples = max(0, int(round(max(0.0, silence_sec) * target_sr)))
    chunks: list[np.ndarray] = []
    silence = np.zeros(silence_samples, dtype=np.float32)
    for idx, path in enumerate(wav_paths):
        if not path.is_file():
            raise AudioError(f"Missing audio file: {path.name}")
        data, sr = read_mono(path, target_sr)
        if idx > 0 and silence_samples > 0:
            chunks.append(silence)
        chunks.append(data)
    combined = np.concatenate(chunks)
    # Avoid clipping: only normalize if peak exceeds 0.98.
    peak = float(np.max(np.abs(combined))) if combined.size else 0.0
    if peak > 0.98:
        combined = combined * (0.98 / peak)
    sf.write(str(out_path), combined, target_sr, subtype="PCM_16")
    return float(len(combined) / target_sr)


def build_export_zip(
    out_zip: Path,
    combined_wav: Path,
    line_entries: list[dict],
    manifest: dict,
) -> None:
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.write(combined_wav, "dialogue.wav")
        for entry in line_entries:
            zf.write(entry["abs_path"], entry["zip_name"])
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        readme = (
            "Qwen3-TTS Studio — dialogue export\n"
            f"Project: {manifest.get('project', {}).get('title', '')}\n"
            f"Created: {manifest.get('created_at', '')}\n"
            f"Combined audio: dialogue.wav (24 kHz mono PCM16)\n"
            f"Silence between lines: {manifest.get('silence_sec', 0)} s\n"
            "Individual lines are in lines/ in dialogue order.\n"
            "See manifest.json for text, voices, directions and timings.\n"
        )
        zf.writestr("README.txt", readme)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def which_ffmpeg() -> str | None:
    return shutil.which("ffmpeg")
