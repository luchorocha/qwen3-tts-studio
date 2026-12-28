from __future__ import annotations

import numpy as np
import pytest
import soundfile as sf

from app.audio import AudioError, build_export_zip, concat_with_silence, normalize_reference, wav_duration
from app.directions import build_instruction, describe_delivery, describe_emotion
from app.validation import (
    ValidationError,
    canonical_language,
    canonical_speaker,
    resolve_model,
    validate_params,
    validate_seed,
    validate_text,
)


def test_directions_build_instruction():
    instr = build_instruction("anger", "shout")
    assert "furious and frustrated" in instr
    assert "shouting loudly" in instr
    assert "Spanish" in instr
    assert describe_emotion("unknown-style") == "unknown-style"
    assert describe_delivery("") == ""
    assert build_instruction("", "") == ""
    assert "Speak the line in Spanish" in build_instruction("fear", "", "Spanish")
    assert "in English" in build_instruction("fear", "", "English")
    assert "naturally" in build_instruction("fast", "", "Auto") or "naturally" in build_instruction("", "fast", "Auto")


def test_validation_helpers():
    assert canonical_language("spanish") == "Spanish"
    assert canonical_language("") == "Spanish"
    with pytest.raises(ValidationError):
        canonical_language("Klingon")
    assert canonical_speaker("ryan") == "Ryan"
    with pytest.raises(ValidationError):
        canonical_speaker("nobody")
    assert validate_seed("42") == 42
    assert validate_seed("") is None
    with pytest.raises(ValidationError):
        validate_seed(-1)
    with pytest.raises(ValidationError):
        validate_text("   ")
    with pytest.raises(ValidationError):
        validate_text("x" * 801)

    params = validate_params({"temperature": 0.5, "top_k": 20, "seed": 5})
    assert params["temperature"] == 0.5 and params["top_k"] == 20
    assert "seed" not in params
    assert params["max_new_tokens"] == 1024
    with pytest.raises(ValidationError):
        validate_params({"temperature": 5})
    with pytest.raises(ValidationError):
        validate_params({"top_k": 1.5})
    with pytest.raises(ValidationError):
        validate_params({"do_sample": "yes"})
    with pytest.raises(ValidationError):
        validate_params({"bogus": 1})

    assert resolve_model(None, "base") == "Qwen3-TTS-12Hz-0.6B-Base"
    assert resolve_model(None, "custom_voice") == "Qwen3-TTS-12Hz-1.7B-CustomVoice"
    with pytest.raises(ValidationError):
        resolve_model("Qwen3-TTS-12Hz-1.7B-CustomVoice", "base")
    with pytest.raises(ValidationError):
        resolve_model("Qwen3-TTS-12Hz-0.6B-Base", "custom_voice")


def test_normalize_reference_and_concat(tmp_path, sample_audio):
    dst = tmp_path / "norm.wav"
    duration, sr = normalize_reference(sample_audio, dst)
    assert sr == 24000
    assert 1.1 < duration < 1.3
    assert abs(wav_duration(dst) - duration) < 0.01

    # 16 kHz stereo input gets converted to mono 24 kHz.
    src16 = tmp_path / "src16.wav"
    sf.write(str(src16), np.zeros((16000, 2), dtype=np.float32), 16000)
    dst16 = tmp_path / "norm16.wav"
    dur16, sr16 = normalize_reference(src16, dst16)
    assert sr16 == 24000 and abs(dur16 - 1.0) < 0.05
    info = sf.info(str(dst16))
    assert info.channels == 1

    bad = tmp_path / "bad.wav"
    bad.write_text("not audio")
    with pytest.raises(AudioError):
        normalize_reference(bad, tmp_path / "out.wav")


def test_normalize_reference_times_out(tmp_path, monkeypatch):
    import subprocess

    from app import audio

    seen = {}

    def fake_run(cmd, **kwargs):
        seen["timeout"] = kwargs.get("timeout")
        raise subprocess.TimeoutExpired(cmd, kwargs.get("timeout"))

    monkeypatch.setattr(audio.subprocess, "run", fake_run)
    dst = tmp_path / "out.wav"
    with pytest.raises(AudioError, match="timed out"):
        normalize_reference(tmp_path / "in.wav", dst)
    assert seen["timeout"] == audio.FFMPEG_TIMEOUT_SEC
    assert not dst.exists()


def test_normalize_reference_clamps_oversized_audio(tmp_path):
    import subprocess

    src = tmp_path / "long.wav"
    subprocess.run(
        [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "anullsrc=r=8000:cl=mono", "-t", "130",
            "-c:a", "pcm_s16le", str(src),
        ],
        check=True,
    )
    duration, sr = normalize_reference(src, tmp_path / "long_norm.wav")
    assert sr == 24000
    assert 120 < duration <= 125.5


def test_concat_with_silence_and_zip(tmp_path, sample_audio):
    combined = tmp_path / "combined.wav"
    silence = 0.5
    dur = concat_with_silence([sample_audio, sample_audio], silence, combined, target_sr=24000)
    line_dur = wav_duration(sample_audio)
    assert abs(dur - (2 * line_dur + silence)) < 0.01
    assert abs(wav_duration(combined) - dur) < 0.01

    out_zip = tmp_path / "export.zip"
    manifest = {"project": {"title": "Test"}, "created_at": "now", "silence_sec": silence}
    build_export_zip(
        out_zip,
        combined,
        [{"abs_path": str(sample_audio), "zip_name": "lines/01_Ana.wav"}],
        manifest,
    )
    import json
    import zipfile

    with zipfile.ZipFile(out_zip) as zf:
        names = set(zf.namelist())
        assert {"dialogue.wav", "lines/01_Ana.wav", "manifest.json", "README.txt"} <= names
        assert json.loads(zf.read("manifest.json"))["project"]["title"] == "Test"

    with pytest.raises(AudioError):
        concat_with_silence([], 0.5, tmp_path / "none.wav")
    with pytest.raises(AudioError):
        concat_with_silence([tmp_path / "missing.wav"], 0.5, tmp_path / "none.wav")
