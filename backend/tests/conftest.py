"""Pytest fixtures: isolated temp data/models dirs + fake inference engine."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
ROOT_DIR = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

_TMP = Path(tempfile.mkdtemp(prefix="qwen3-tts-test-"))
os.environ["QWEN_TTS_DATA_DIR"] = str(_TMP / "data")
os.environ["QWEN_TTS_MODELS_DIR"] = str(_TMP / "models")
os.environ["QWEN_TTS_FAKE_ENGINE"] = "1"
os.environ["QWEN_TTS_THREADS"] = "2"
os.environ["QWEN_TTS_DEVICE"] = "cpu"

from app.config import MODEL_REGISTRY, STT_MODEL_REGISTRY, model_dir, stt_model_dir  # noqa: E402

for _mid in MODEL_REGISTRY:
    _dir = model_dir(_mid)
    _dir.mkdir(parents=True, exist_ok=True)
    (_dir / "config.json").write_text("{}", encoding="utf-8")
    (_dir / "model.safetensors").write_bytes(b"")

# Dummy STT checkpoints: the fake worker engine never reads them, but the
# API's installed checks inspect config.json + model.bin presence.
for _mid in STT_MODEL_REGISTRY:
    _dir = stt_model_dir(_mid)
    _dir.mkdir(parents=True, exist_ok=True)
    (_dir / "config.json").write_text("{}", encoding="utf-8")
    (_dir / "model.bin").write_bytes(b"")


@pytest.fixture(scope="session")
def client():
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="session")
def sample_audio(tmp_path_factory) -> Path:
    """A real 1-second 24 kHz mono WAV produced by FFmpeg (no qwen needed)."""
    import subprocess

    out = tmp_path_factory.mktemp("audio") / "sample.wav"
    subprocess.run(
        [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=1.2",
            "-ar", "24000", "-ac", "1", "-c:a", "pcm_s16le", str(out),
        ],
        check=True,
    )
    return out


@pytest.fixture(scope="session")
def cleanup_tmp():
    yield
    shutil.rmtree(_TMP, ignore_errors=True)
