"""VoxCPM2 optional-engine tests (no real voxcpm weights or package needed)."""
from __future__ import annotations

import json
import sys
import time
import types
from pathlib import Path

import numpy as np


class _FakeTTSModel:
    sample_rate = 48000


class FakeVoxCPM:
    """Stand-in for voxcpm.VoxCPM so the worker path can be tested offline."""

    instances: list = []
    last_generate: tuple | None = None

    def __init__(self) -> None:
        self.tts_model = _FakeTTSModel()

    @classmethod
    def from_pretrained(cls, path, **kwargs):
        inst = cls()
        inst.path = path
        inst.load_kwargs = kwargs
        cls.instances.append(inst)
        return inst

    def generate(self, text, **kwargs):
        FakeVoxCPM.last_generate = (text, kwargs)
        return np.full(int(0.5 * 48000), 0.1, dtype=np.float32)


def _install_fake_voxcpm(monkeypatch) -> None:
    module = types.ModuleType("voxcpm")
    module.VoxCPM = FakeVoxCPM
    monkeypatch.setitem(sys.modules, "voxcpm", module)


def _payload(tmp_path: Path, **overrides) -> dict:
    ref = tmp_path / "ref.wav"
    if not ref.exists():
        ref.write_bytes(b"RIFFfake")
    payload = {
        "model_id": "VoxCPM2",
        "ref_path": str(ref),
        "ref_text": "Hola, me llamo Valeria.",
        "text": "Buenas noches, esto es una prueba.",
        "language": "Spanish",
        "emotion": "calm",
        "delivery": "whisper",
        "params": {},
        "seed": 7,
        "output_path": str(tmp_path / "out.wav"),
    }
    payload.update(overrides)
    return payload


def test_voxcpm_engine_load_and_clone(monkeypatch, tmp_path):
    from app.config import MODELS_DIR
    from worker.engine import Engine

    _install_fake_voxcpm(monkeypatch)
    FakeVoxCPM.instances.clear()
    FakeVoxCPM.last_generate = None

    engine = Engine(MODELS_DIR, "cpu", threads=2)
    info = engine.load_model("VoxCPM2")
    assert info["backend"] == "voxcpm"
    assert engine.backend == "voxcpm"
    assert FakeVoxCPM.instances, "VoxCPM.from_pretrained was not called"
    assert FakeVoxCPM.instances[-1].load_kwargs["device"] == "cpu"
    assert FakeVoxCPM.instances[-1].load_kwargs["optimize"] is False

    # CPU runs force float32 into the checkpoint config (bf16 is emulated here).
    cfg = json.loads((MODELS_DIR / "VoxCPM2" / "config.json").read_text(encoding="utf-8"))
    assert cfg["dtype"] == "float32"

    emits: list[dict] = []
    out = engine.generate_clone(_payload(tmp_path), emits.append)

    text, kwargs = FakeVoxCPM.last_generate
    assert text.startswith("(") and "Buenas noches" in text
    assert "calm" in text and "whisper" in text  # emotion + delivery style prefix
    assert kwargs["reference_wav_path"].endswith("ref.wav")
    assert kwargs["prompt_wav_path"].endswith("ref.wav")  # transcript -> ultimate mode
    assert kwargs["prompt_text"] == "Hola, me llamo Valeria."
    assert kwargs["retry_badcase"] is False

    assert out["backend"] == "voxcpm"
    assert out["clone_mode"] == "ultimate"
    assert out["sample_rate"] == 48000
    assert out["duration_sec"] == 0.5
    assert out["rtf"] is not None and out["rtf"] >= 0
    assert Path(out["audio_path"]).is_file()
    stages = {e["stage"] for e in emits}
    assert "generating" in stages and "decoding" in stages
    assert any(0 < e["progress"] < 1 for e in emits if e["stage"] == "generating")


def test_voxcpm_reference_only_without_transcript(monkeypatch, tmp_path):
    from app.config import MODELS_DIR
    from worker.engine import Engine

    _install_fake_voxcpm(monkeypatch)
    FakeVoxCPM.last_generate = None

    engine = Engine(MODELS_DIR, "cpu", threads=2)
    out = engine.generate_clone(_payload(tmp_path, ref_text="", emotion="", delivery=""), lambda _m: None)

    text, kwargs = FakeVoxCPM.last_generate
    assert text == "Buenas noches, esto es una prueba."  # no style prefix
    assert "prompt_text" not in kwargs and "prompt_wav_path" not in kwargs
    assert kwargs["reference_wav_path"].endswith("ref.wav")
    assert out["clone_mode"] == "reference_only"
    assert out["sample_rate"] == 48000


def test_voxcpm_unload_frees_engine(monkeypatch, tmp_path):
    from app.config import MODELS_DIR
    from worker.engine import Engine

    _install_fake_voxcpm(monkeypatch)
    engine = Engine(MODELS_DIR, "cpu", threads=2)
    engine.load_model("VoxCPM2")
    assert engine.backend == "voxcpm"
    status = engine.unload_model()
    assert status["loaded_model"] is None
    assert status["backend"] is None


def test_api_accepts_voxcpm2_clone_generation(client, sample_audio):
    with open(sample_audio, "rb") as fh:
        r = client.post(
            "/api/voices",
            data={"name": "Valeria", "transcript": "hola que tal", "is_default": "true"},
            files={"file": ("sample.wav", fh, "audio/wav")},
        )
    assert r.status_code == 201, r.text
    voice_id = r.json()["id"]

    r = client.post(
        "/api/generations",
        json={
            "voice_id": voice_id,
            "model_id": "VoxCPM2",
            "text": "Prueba del segundo motor.",
            "language": "Spanish",
            "emotion": "happiness",
            "delivery": "fast",
            "seed": 5,
            "params": {},
        },
    )
    assert r.status_code == 201, r.text
    gen = r.json()
    assert gen["model_id"] == "VoxCPM2"

    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        gen = client.get(f"/api/generations/{gen['id']}").json()
        if gen["status"] in ("done", "error"):
            break
        time.sleep(0.1)
    assert gen["status"] == "done", gen.get("error")
    assert gen["model_id"] == "VoxCPM2"


def test_default_engine_can_be_switched_to_voxcpm(client, sample_audio):
    """VoxCPM2 can be made the default engine and is then used everywhere."""
    r = client.post("/api/system/default-base-model", json={"model_id": "VoxCPM2"})
    assert r.status_code == 200, r.text
    assert r.json()["default_base_model"] == "VoxCPM2"

    opts = client.get("/api/options").json()
    assert opts["default_base_model"] == "VoxCPM2"
    vox = next(m for m in opts["models"] if m["id"] == "VoxCPM2")
    assert vox["is_default"] is True

    # New dialogue projects inherit the default engine.
    r = client.post("/api/projects", json={"title": "Proyecto motor VoxCPM2"})
    assert r.status_code == 201, r.text
    assert r.json()["base_model_id"] == "VoxCPM2"
    client.delete(f"/api/projects/{r.json()['id']}")

    # A generation without an explicit model_id uses it too.
    with open(sample_audio, "rb") as fh:
        voice = client.post(
            "/api/voices",
            data={"name": "Voz por defecto", "transcript": "hola"},
            files={"file": ("sample.wav", fh, "audio/wav")},
        ).json()
    r = client.post("/api/generations", json={"voice_id": voice["id"], "text": "hola", "language": "Spanish"})
    assert r.status_code == 201, r.text
    assert r.json()["model_id"] == "VoxCPM2"
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        gen = client.get(f"/api/generations/{r.json()['id']}").json()
        if gen["status"] in ("done", "error"):
            break
        time.sleep(0.1)
    assert gen["status"] == "done", gen.get("error")

    # Invalid targets are rejected.
    r = client.post("/api/system/default-base-model", json={"model_id": "Qwen3-TTS-12Hz-1.7B-CustomVoice"})
    assert r.status_code == 400 and "Base" in r.json()["detail"]
    r = client.post("/api/system/default-base-model", json={"model_id": "Not-A-Model"})
    assert r.status_code == 400

    # Restore the shipped default so other tests keep their expectations.
    r = client.post("/api/system/default-base-model", json={"model_id": "Qwen3-TTS-12Hz-0.6B-Base"})
    assert r.status_code == 200
    assert client.get("/api/options").json()["default_base_model"] == "Qwen3-TTS-12Hz-0.6B-Base"


def test_api_rejects_unknown_base_model(client, sample_audio):
    with open(sample_audio, "rb") as fh:
        r = client.post(
            "/api/voices",
            data={"name": "Rara", "transcript": "hola"},
            files={"file": ("sample.wav", fh, "audio/wav")},
        )
    assert r.status_code == 201, r.text
    r = client.post(
        "/api/generations",
        json={"voice_id": r.json()["id"], "model_id": "Not-A-Model", "text": "hola", "language": "Spanish"},
    )
    assert r.status_code == 400
    assert "Unknown model" in r.json()["detail"]
