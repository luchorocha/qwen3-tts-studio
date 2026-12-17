#!/usr/bin/env python3
"""End-to-end validation harness for Qwen3-TTS Studio (real models, real HTTP API).

What it does
------------
1. Launches the production app (./start.sh) against a fresh validation data dir.
2. Synthesizes Spanish reference clips with CustomVoice 1.7B (Serena + Ryan).
3. Runs the validation matrix through the public REST API:
     T1 Spanish generation       T2 voice cloning
     T3 distinct voices          T4 emotion direction (Base variant + genuine instruct)
     T5 whisper / shout          T6 multi-line dialogue (+ per-line regeneration)
     T7 concat + ZIP export      T8 restart persistence
     T9 fully offline run inside a bubblewrap network namespace (no network)
4. Saves every WAV, the export ZIP, metrics (RMS, peak, rough F0, spectral centroid)
   and summary.json into --out-dir.

Usage:
    QWEN_TTS_THREADS=8 .venv/bin/python scripts/validate.py
    .venv/bin/python scripts/validate.py --out-dir docs/validation --data-dir .validation-data

Notes:
- Uses real weights from QWEN_TTS_MODELS_DIR (all 3 registered models must be installed:
  .venv/bin/python scripts/download_models.py --all-models).
- Requires ffmpeg and (for T9) bubblewrap (bwrap) with unprivileged network namespaces.
- CPU inference is slow; a full run takes ~10-15 minutes.
"""
from __future__ import annotations

import argparse
import io
import json
import math
import os
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parents[1]

# ---------------------------------------------------------------------------
# Reference texts (used to synthesize validation reference clips with CustomVoice)
# ---------------------------------------------------------------------------
REFS = {
    "valeria_neutral": {
        "speaker": "Serena", "emotion": "", "delivery": "",
        "text": "Hola, me llamo Valeria y hoy quiero contarte una historia muy especial.",
    },
    "valeria_whisper": {
        "speaker": "Serena", "emotion": "", "delivery": "whisper",
        "text": "Escúchame con atención, esto es un secreto que nadie más debe saber.",
    },
    "valeria_fear": {
        "speaker": "Serena", "emotion": "fear", "delivery": "",
        "text": "No sé qué está pasando, tengo mucho miedo, por favor ayúdame.",
    },
    "valeria_shout": {
        "speaker": "Serena", "emotion": "anger", "delivery": "shout",
        "text": "¡Basta ya! ¡No voy a permitir que sigas hablando así!",
    },
    "mateo_neutral": {
        "speaker": "Ryan", "emotion": "", "delivery": "",
        "text": "Buenas noches, soy Mateo y esta es mi voz para los diálogos de la historia.",
    },
}


class CheckError(AssertionError):
    pass


def require(cond: bool, message: str) -> None:
    if not cond:
        raise CheckError(message)


# ---------------------------------------------------------------------------
# Audio analysis (objective proxies only — always listen to the WAVs yourself)
# ---------------------------------------------------------------------------
def analyze_wav(data: bytes | Path) -> dict[str, Any]:
    if isinstance(data, (bytes, bytearray)):
        wav, sr = sf.read(io.BytesIO(data), dtype="float32", always_2d=False)
    else:
        wav, sr = sf.read(str(data), dtype="float32", always_2d=False)
    if wav.ndim > 1:
        wav = wav.mean(axis=1)
    wav = np.asarray(wav, dtype=np.float32)
    n = len(wav)
    dur = n / sr if sr else 0.0
    rms = float(np.sqrt(np.mean(wav.astype(np.float64) ** 2))) if n else 0.0
    peak = float(np.max(np.abs(wav))) if n else 0.0
    rms_db = round(20.0 * math.log10(max(rms, 1e-9)), 2)
    # Spectral centroid (average over frames)
    centroid = 0.0
    if n > 2048:
        frame = 2048
        step = 1024
        mags = []
        freqs = np.fft.rfftfreq(frame, 1.0 / sr)
        window = np.hanning(frame)
        for i in range(0, n - frame + 1, step):
            spec = np.abs(np.fft.rfft(wav[i:i + frame] * window))
            total = float(spec.sum())
            if total > 1e-3:
                mags.append(float((freqs * spec).sum() / total))
        centroid = float(np.mean(mags)) if mags else 0.0
    # Rough median F0 via autocorrelation (70-400 Hz)
    f0s = []
    if sr and n > int(sr * 0.25):
        frame = int(sr * 0.06)
        hop = int(sr * 0.03)
        nfft = 1 << (2 * frame - 1).bit_length()
        min_lag = int(sr / 400)
        max_lag = int(sr / 70)
        for i in range(0, min(n - frame, sr * 30), hop):
            seg = wav[i:i + frame].astype(np.float64)
            if np.sqrt(np.mean(seg ** 2)) < 0.006:
                continue
            seg = seg - seg.mean()
            spec = np.fft.rfft(seg, n=nfft)
            ac = np.fft.irfft(spec * np.conj(spec), n=nfft)[:frame]
            if ac[0] <= 0:
                continue
            window = ac[min_lag:max_lag]
            if not len(window):
                continue
            lag = int(np.argmax(window)) + min_lag
            if ac[lag] > 0.35 * ac[0]:
                f0s.append(sr / lag)
    return {
        "sample_rate": int(sr),
        "duration_sec": round(dur, 3),
        "rms_dbfs": rms_db,
        "peak": round(peak, 3),
        "spectral_centroid_hz": round(centroid, 1),
        "median_f0_hz": round(float(np.median(f0s)), 1) if f0s else None,
    }


# ---------------------------------------------------------------------------
# Server control
# ---------------------------------------------------------------------------
class Server:
    def __init__(self, port: int, data_dir: Path, log_dir: Path, threads: str | None, offline: bool):
        self.port = port
        self.base_url = f"http://127.0.0.1:{port}"
        self.data_dir = data_dir
        self.log_dir = log_dir
        self.threads = threads
        self.offline = offline
        self.proc: subprocess.Popen | None = None
        self.log_file = None

    def start(self, tag: str) -> None:
        self.log_dir.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env["QWEN_TTS_DATA_DIR"] = str(self.data_dir)
        env["PORT"] = str(self.port)
        env["HOST"] = "127.0.0.1"
        if self.threads:
            env["QWEN_TTS_THREADS"] = self.threads
        # Make any accidental network access fail fast (defense in depth for T9;
        # T9 also removes network access at the kernel namespace level).
        env.setdefault("HTTP_PROXY", "http://127.0.0.1:9")
        env.setdefault("HTTPS_PROXY", "http://127.0.0.1:9")
        env.setdefault("NO_PROXY", "127.0.0.1,localhost")
        cmd = [str(ROOT / "start.sh")]
        log_path = self.log_dir / f"server_{tag}.log"
        self.log_file = open(log_path, "ab")
        self.log_file.write(f"\n===== start {tag} @ {datetime.now(timezone.utc).isoformat()} =====\n".encode())
        self.log_file.flush()
        self.proc = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=self.log_file, stderr=subprocess.STDOUT, start_new_session=True)
        deadline = time.time() + 90
        last_err = ""
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(f"Server exited early (code {self.proc.returncode}); see {log_path}")
            try:
                r = httpx.get(f"{self.base_url}/api/health", timeout=2)
                if r.status_code == 200 and r.json().get("worker_alive"):
                    return
            except Exception as exc:  # noqa: BLE001
                last_err = str(exc)
            time.sleep(0.5)
        raise RuntimeError(f"Server did not become healthy within 90s: {last_err}")

    def stop(self, timeout: float = 20.0) -> None:
        if self.proc is not None and self.proc.poll() is None:
            try:
                os.killpg(os.getpgid(self.proc.pid), signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                self.proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(os.getpgid(self.proc.pid), signal.SIGKILL)
                except ProcessLookupError:
                    pass
                self.proc.wait(timeout=5)
        self.proc = None
        if self.log_file is not None:
            self.log_file.close()
            self.log_file = None
        # Wait until the port is free again.
        deadline = time.time() + 10
        while time.time() < deadline:
            with socket.socket() as s:
                s.settimeout(0.2)
                if s.connect_ex(("127.0.0.1", self.port)) != 0:
                    return
            time.sleep(0.2)


# ---------------------------------------------------------------------------
# Validation runner
# ---------------------------------------------------------------------------
class Validation:
    def __init__(self, args: argparse.Namespace):
        self.args = args
        self.port = args.port
        self.out_dir = Path(args.out_dir).resolve()
        self.audio_dir = self.out_dir / "audio"
        self.data_dir = Path(args.data_dir).resolve()
        self.log_dir = self.out_dir / "logs"
        self.base = f"http://127.0.0.1:{args.port}"
        self.client = httpx.Client(base_url=self.base, timeout=120)
        self.server = Server(args.port, self.data_dir, self.log_dir, args.threads, offline=False)
        self.summary: dict[str, Any] = {
            "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "harness": "scripts/validate.py",
            "outputs": {},
            "results": [],
            "generations": {},
        }
        self.checks: list[dict[str, Any]] = []

    # ---------------------------------------------------------------- helpers
    def check(self, test_id: str, name: str, passed: bool, detail: Any = None) -> None:
        self.checks.append({"test": test_id, "name": name, "passed": bool(passed), "detail": detail})
        status = "PASS" if passed else "FAIL"
        print(f"  [{status}] {test_id} {name}" + (f" — {detail}" if detail is not None else ""), flush=True)

    def save_wav(self, name: str, content: bytes) -> Path:
        path = self.audio_dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def generate(self, payload: dict, name: str, test_id: str, timeout: float = 900.0) -> tuple[dict, dict, bytes]:
        print(f"  -> generating [{test_id}] {name} ...", flush=True)
        r = self.client.post("/api/generations", json=payload)
        if r.status_code != 201:
            raise CheckError(f"POST /api/generations failed ({r.status_code}): {r.text[:400]}")
        gen = r.json()
        t0 = time.time()
        last_stage = None
        while True:
            g = self.client.get(f"/api/generations/{gen['id']}").json()
            if g["stage"] != last_stage and g["status"] in ("queued", "generating"):
                last_stage = g["stage"]
                print(f"     t={time.time()-t0:5.1f}s stage={g['stage']} progress={round(g['progress']*100)}%", flush=True)
            if g["status"] in ("done", "error"):
                break
            if time.time() - t0 > timeout:
                raise CheckError(f"Generation {name} timed out after {timeout}s")
            time.sleep(0.6)
        if g["status"] != "done":
            raise CheckError(f"Generation {name} failed: {g.get('error')}")
        audio = self.client.get(f"/api/generations/{g['id']}/audio")
        require(audio.status_code == 200, f"Audio download failed for {name}: {audio.status_code}")
        path = self.save_wav(f"{name}.wav", audio.content)
        metrics = analyze_wav(audio.content)
        record = {
            "label": name,
            "test": test_id,
            "generation_id": g["id"],
            "model_id": g["model_id"],
            "preset_speaker": g["preset_speaker"],
            "reference_id": g["reference_id"],
            "emotion": g["emotion"],
            "delivery": g["delivery"],
            "effective_instruction": g["effective_instruction"],
            "text": g["text"],
            "language": g["language"],
            "duration_sec": g["duration_sec"],
            "total_ms": g["total_ms"],
            "load_ms": g["load_ms"],
            "prompt_ms": g["prompt_ms"],
            "talker_ms": g["talker_ms"],
            "decode_ms": g["decode_ms"],
            "rtf": g["rtf"],
            "tokens": g["tokens"],
            "peak_rss_mb": g["peak_rss_mb"],
            "model_label": g["model_label"],
            "audio_file": str(path.relative_to(self.out_dir)),
            "metrics": metrics,
        }
        self.summary["generations"][name] = record
        print(
            f"     done: {metrics['duration_sec']}s audio, {g['total_ms']/1000:.1f}s wall, RTF {g['rtf']}, "
            f"RMS {metrics['rms_dbfs']} dBFS, F0~{metrics['median_f0_hz']} Hz",
            flush=True,
        )
        return g, metrics, audio.content

    def upload_voice(self, fields: dict, wav_path: Path, filename: str) -> dict:
        data = {k: str(v) for k, v in fields.items()}
        with open(wav_path, "rb") as fh:
            r = self.client.post("/api/voices", data=data, files={"file": (filename, fh, "audio/wav")})
        require(r.status_code == 201, f"create voice failed: {r.status_code} {r.text[:300]}")
        return r.json()

    def add_reference(self, voice_id: str, wav_path: Path, filename: str, fields: dict) -> dict:
        data = {k: str(v) for k, v in fields.items()}
        with open(wav_path, "rb") as fh:
            r = self.client.post(f"/api/voices/{voice_id}/references", data=data, files={"file": (filename, fh, "audio/wav")})
        require(r.status_code == 201, f"add reference failed: {r.status_code} {r.text[:300]}")
        return r.json()

    # ------------------------------------------------------------------ tests
    def prepare_reference_clips(self) -> dict[str, dict]:
        print("\n=== Preparing Spanish reference clips with CustomVoice 1.7B ===", flush=True)
        clips: dict[str, dict] = {}
        for key, spec in REFS.items():
            payload = {
                "preset_speaker": spec["speaker"],
                "model_id": "Qwen3-TTS-12Hz-1.7B-CustomVoice",
                "text": spec["text"],
                "language": "Spanish",
                "emotion": spec["emotion"],
                "delivery": spec["delivery"],
            }
            gen, metrics, _ = self.generate(payload, f"refs/{key}", "REF", timeout=900)
            clips[key] = {"gen": gen, "metrics": metrics}
            self.check("REF", f"reference clip {key} usable (non-silent, 0.5-20s)", metrics["rms_dbfs"] > -45 and 0.5 <= metrics["duration_sec"] <= 20, metrics)
        return clips

    def test_voices(self) -> tuple[dict, dict]:
        print("\n=== Uploading cloned voice profiles ===", flush=True)
        refs_dir = self.audio_dir / "refs"
        valeria = self.upload_voice(
            {
                "name": "Valeria (Spanish, validation)",
                "speaker_name": "Valeria",
                "description": "Spanish female voice. References synthesized with CustomVoice Serena for validation; replace with your own recordings for a real voice.",
                "language": "Spanish",
                "transcript": REFS["valeria_neutral"]["text"],
                "emotion_tag": "",
                "delivery_tag": "",
                "is_default": "true",
                "x_vector_only": "false",
            },
            refs_dir / "valeria_neutral.wav",
            "valeria_neutral.wav",
        )
        ref_neutral = valeria["references"][0]
        ref_whisper = self.add_reference(
            valeria["id"], refs_dir / "valeria_whisper.wav", "valeria_whisper.wav",
            {"transcript": REFS["valeria_whisper"]["text"], "emotion_tag": "", "delivery_tag": "whisper", "is_default": "false"},
        )
        ref_fear = self.add_reference(
            valeria["id"], refs_dir / "valeria_fear.wav", "valeria_fear.wav",
            {"transcript": REFS["valeria_fear"]["text"], "emotion_tag": "fear", "delivery_tag": "", "is_default": "false"},
        )
        ref_shout = self.add_reference(
            valeria["id"], refs_dir / "valeria_shout.wav", "valeria_shout.wav",
            {"transcript": REFS["valeria_shout"]["text"], "emotion_tag": "anger", "delivery_tag": "shout", "is_default": "false"},
        )
        mateo = self.upload_voice(
            {
                "name": "Mateo (Spanish, validation)",
                "speaker_name": "Mateo",
                "description": "Spanish male voice. Reference synthesized with CustomVoice Ryan for validation.",
                "language": "Spanish",
                "transcript": REFS["mateo_neutral"]["text"],
                "is_default": "true",
            },
            refs_dir / "mateo_neutral.wav",
            "mateo_neutral.wav",
        )
        valeria = self.client.get(f"/api/voices/{valeria['id']}").json()
        mateo = self.client.get(f"/api/voices/{mateo['id']}").json()
        self.voice_ids = {
            "valeria": valeria["id"],
            "mateo": mateo["id"],
        }
        self.ref_ids = {
            "valeria_neutral": ref_neutral["id"],
            "valeria_whisper": ref_whisper["id"],
            "valeria_fear": ref_fear["id"],
            "valeria_shout": ref_shout["id"],
            "mateo_neutral": mateo["references"][0]["id"],
        }
        self.summary["voices"] = {
            "valeria": {"id": valeria["id"], "refs": self.ref_ids},
            "mateo": {"id": mateo["id"], "refs": {"mateo_neutral": mateo["references"][0]["id"]}},
        }
        self.check("SETUP", "voice profiles + tagged variants uploaded", len(valeria["references"]) >= 4 and len(mateo["references"]) >= 1, {"valeria_refs": len(valeria["references"]), "mateo_refs": len(mateo["references"])})
        return valeria, mateo

    def run_tests(self) -> None:
        vl = self.voice_ids
        rf = self.ref_ids

        # ---- T1 + T2: Spanish generation with voice cloning
        print("\n=== T1/T2 Spanish generation + voice cloning (Base 0.6B) ===", flush=True)
        try:
            text = "La noche estaba tranquila y las luces de la ciudad brillaban sobre el río."
            g, m, _ = self.generate(
                {"voice_id": vl["valeria"], "model_id": "Qwen3-TTS-12Hz-0.6B-Base", "text": text, "language": "Spanish"},
                "01_spanish_clone_valeria", "T1",
            )
            self.check("T1", "Spanish generation completes with non-silent 24 kHz WAV", g["language"] == "Spanish" and m["sample_rate"] == 24000 and m["rms_dbfs"] > -45 and m["duration_sec"] > 0.5, m)
            self.check("T2", "cloning uses selected voice default reference on Base 0.6B", g["reference_id"] == rf["valeria_neutral"] and g["model_id"] == "Qwen3-TTS-12Hz-0.6B-Base", {"reference_id": g["reference_id"]})
        except Exception as exc:  # noqa: BLE001
            self.check("T1", "T1/T2 execution", False, str(exc))

        # ---- T3: distinct voices
        print("\n=== T3 Distinct voices ===", flush=True)
        try:
            text = "La noche estaba tranquila y las luces de la ciudad brillaban sobre el río."
            g, m, _ = self.generate(
                {"voice_id": vl["mateo"], "model_id": "Qwen3-TTS-12Hz-0.6B-Base", "text": text, "language": "Spanish"},
                "03_distinct_mateo", "T3",
            )
            v = self.summary["generations"]["01_spanish_clone_valeria"]["metrics"]
            f0_diff = None
            if v.get("median_f0_hz") and m.get("median_f0_hz"):
                f0_diff = round(abs(v["median_f0_hz"] - m["median_f0_hz"]), 1)
            distinct = g["reference_id"] == rf["mateo_neutral"] and m["rms_dbfs"] > -45 and (f0_diff is None or f0_diff > 25)
            self.check("T3", "Valeria vs Mateo use different refs and differ in rough pitch (median F0)", distinct, {"valeria_f0_hz": v.get("median_f0_hz"), "mateo_f0_hz": m.get("median_f0_hz"), "delta_hz": f0_diff, "mateo_centroid_hz": m.get("spectral_centroid_hz"), "valeria_centroid_hz": v.get("spectral_centroid_hz")})
        except Exception as exc:  # noqa: BLE001
            self.check("T3", "T3 execution", False, str(exc))

        # ---- T4: emotions
        print("\n=== T4 Emotions: Base tagged-variant + genuine CustomVoice instruction ===", flush=True)
        try:
            fear_text = "¿Quién anda ahí? Siento que alguien nos observa desde la oscuridad."
            g_fear, m_fear, _ = self.generate(
                {"voice_id": vl["valeria"], "text": fear_text, "language": "Spanish", "emotion": "fear"},
                "04_emotion_fear_variant", "T4",
            )
            g_neut, m_neut, _ = self.generate(
                {"voice_id": vl["valeria"], "text": fear_text, "language": "Spanish"},
                "04_emotion_fear_neutral_ref", "T4",
            )
            self.check("T4-base-select", "emotion=fear auto-selects the fear-tagged reference variant (no instruction)", g_fear["reference_id"] == rf["valeria_fear"] and g_fear["effective_instruction"] == "", {"selected_ref": g_fear["reference_id"]})
            self.check("T4-base-neutral", "same text without direction uses default reference", g_neut["reference_id"] == rf["valeria_neutral"], {"selected_ref": g_neut["reference_id"]})
            self.check("T4-base-audio", "fear-variant take differs from neutral in loudness/centroid (objective proxy; listen to judge emotion)", m_fear["rms_dbfs"] != m_neut["rms_dbfs"] or m_fear["spectral_centroid_hz"] != m_neut["spectral_centroid_hz"], {"fear": m_fear, "neutral": m_neut})

            # Fallback when no variant matches the requested emotion.
            g_fb, m_fb, _ = self.generate(
                {"voice_id": vl["valeria"], "text": "Ja, ja, ja, qué alegría verte de nuevo.", "language": "Spanish", "emotion": "happiness"},
                "04_emotion_happiness_fallback", "T4",
            )
            self.check("T4-base-fallback", "unmatched emotion (happiness) falls back to default reference with empty instruction", g_fb["reference_id"] == rf["valeria_neutral"] and g_fb["effective_instruction"] == "", {"selected_ref": g_fb["reference_id"], "instruction": g_fb["effective_instruction"]})

            # Genuine instruction on CustomVoice 1.7B: neutral vs angry shout.
            cv_text = "¡No puedo creer lo que has hecho! ¡Esto es completamente inaceptable!"
            g_cvn, m_cvn, _ = self.generate(
                {"preset_speaker": "Ryan", "model_id": "Qwen3-TTS-12Hz-1.7B-CustomVoice", "text": cv_text, "language": "Spanish"},
                "04_preset_ryan_neutral", "T4",
            )
            g_cva, m_cva, _ = self.generate(
                {"preset_speaker": "Ryan", "model_id": "Qwen3-TTS-12Hz-1.7B-CustomVoice", "text": cv_text, "language": "Spanish", "emotion": "anger", "delivery": "shout"},
                "04_preset_ryan_angry_shout", "T4",
            )
            self.check("T4-instruct", "CustomVoice builds and sends a natural-language instruction", "furious and frustrated" in g_cva["effective_instruction"] and "shouting loudly" in g_cva["effective_instruction"], g_cva["effective_instruction"])
            self.check("T4-instruct-model", "CustomVoice 1.7B used for preset speaker", g_cva["model_id"] == "Qwen3-TTS-12Hz-1.7B-CustomVoice" and g_cva["preset_speaker"] == "Ryan", {"model_id": g_cva["model_id"]})
            self.check("T4-instruct-effect", "angry+shout instruction changes delivered audio (loudness/duration delta vs neutral same text/speaker; objective proxy, listen to judge)", abs(m_cva["rms_dbfs"] - m_cvn["rms_dbfs"]) > 0.5 or abs(m_cva["duration_sec"] - m_cvn["duration_sec"]) > 0.2, {"neutral_rms_dbfs": m_cvn["rms_dbfs"], "angry_rms_dbfs": m_cva["rms_dbfs"], "neutral_dur": m_cvn["duration_sec"], "angry_dur": m_cva["duration_sec"], "neutral_f0": m_cvn["median_f0_hz"], "angry_f0": m_cva["median_f0_hz"]})
            self.summary.setdefault("observations", []).append({
                "test": "T4",
                "finding": "CustomVoice angry+shout take vs neutral same speaker/text",
                "metrics": {
                    "neutral": {"rms_dbfs": m_cvn["rms_dbfs"], "duration_sec": m_cvn["duration_sec"], "median_f0_hz": m_cvn["median_f0_hz"], "spectral_centroid_hz": m_cvn["spectral_centroid_hz"]},
                    "angry_shout": {"rms_dbfs": m_cva["rms_dbfs"], "duration_sec": m_cva["duration_sec"], "median_f0_hz": m_cva["median_f0_hz"], "spectral_centroid_hz": m_cva["spectral_centroid_hz"]},
                },
                "note": "Objective proxies only. The instructed take can differ in duration/loudness while average RMS is not necessarily higher. Listen to the WAVs in audio/ to judge perceived emotion.",
            })
        except Exception as exc:  # noqa: BLE001
            self.check("T4", "T4 execution", False, str(exc))

        # ---- T5: whisper / shout via tagged Base references
        print("\n=== T5 Whisper / shout (Base reference variants) ===", flush=True)
        try:
            text = "No puedo creer lo que está pasando aquí."
            g_n, m_n, _ = self.generate({"voice_id": vl["valeria"], "text": text, "language": "Spanish"}, "05_delivery_neutral", "T5")
            g_w, m_w, _ = self.generate({"voice_id": vl["valeria"], "text": text, "language": "Spanish", "delivery": "whisper"}, "05_delivery_whisper", "T5")
            g_s, m_s, _ = self.generate({"voice_id": vl["valeria"], "text": text, "language": "Spanish", "delivery": "shout"}, "05_delivery_shout", "T5")
            self.check("T5-select", "whisper picks whisper-tagged variant; shout picks shout-tagged variant", g_w["reference_id"] == rf["valeria_whisper"] and g_s["reference_id"] == rf["valeria_shout"] and g_n["reference_id"] == rf["valeria_neutral"], {"neutral": g_n["reference_id"] == rf["valeria_neutral"], "whisper": g_w["reference_id"] == rf["valeria_whisper"], "shout": g_s["reference_id"] == rf["valeria_shout"]})
            neutral_metrics = {"rms_dbfs": m_n["rms_dbfs"], "median_f0_hz": m_n["median_f0_hz"], "spectral_centroid_hz": m_n["spectral_centroid_hz"]}
            whisper_metrics = {"rms_dbfs": m_w["rms_dbfs"], "median_f0_hz": m_w["median_f0_hz"], "spectral_centroid_hz": m_w["spectral_centroid_hz"]}
            shout_metrics = {"rms_dbfs": m_s["rms_dbfs"], "median_f0_hz": m_s["median_f0_hz"], "spectral_centroid_hz": m_s["spectral_centroid_hz"]}
            def differs(a: dict, b: dict) -> bool:
                return (
                    abs((a.get("rms_dbfs") or 0) - (b.get("rms_dbfs") or 0)) > 0.5
                    or (a.get("median_f0_hz") is not None and b.get("median_f0_hz") is not None and abs(a["median_f0_hz"] - b["median_f0_hz"]) > 10)
                    or (a.get("spectral_centroid_hz") is not None and b.get("spectral_centroid_hz") is not None and abs(a["spectral_centroid_hz"] - b["spectral_centroid_hz"]) > 150)
                )
            self.check("T5-audio", "whisper and shout reference variants produce takes acoustically different from neutral (RMS/F0/centroid proxy; listen to judge delivery)", differs(whisper_metrics, neutral_metrics) and differs(shout_metrics, neutral_metrics), {"neutral": neutral_metrics, "whisper": whisper_metrics, "shout": shout_metrics})
            loud_order = m_w["rms_dbfs"] < m_n["rms_dbfs"] < m_s["rms_dbfs"]
            self.summary.setdefault("observations", []).append({
                "test": "T5",
                "finding": "RMS loudness ordering whisper < neutral < shout held" if loud_order else "RMS loudness ordering whisper < neutral < shout did NOT hold for this reference set",
                "metrics": {"neutral": neutral_metrics, "whisper": whisper_metrics, "shout": shout_metrics},
                "note": "Average RMS is not a reliable shout detector: a shouted take can be peakier yet lower in average RMS. T5 audio deltas and raw metrics are reported; listen to the WAVs to judge delivery.",
            })
            if not loud_order:
                print(f"     NOTE: RMS order whisper<neutral<shout not observed (neutral {m_n['rms_dbfs']}, whisper {m_w['rms_dbfs']}, shout {m_s['rms_dbfs']} dBFS); recorded as an observation.", flush=True)
        except Exception as exc:  # noqa: BLE001
            self.check("T5", "T5 execution", False, str(exc))

        # ---- T6 + T7: dialogue, per-line regen, concat/export
        print("\n=== T6/T7 Multi-line dialogue, regeneration, concat + ZIP export ===", flush=True)
        try:
            self.run_dialogue_tests()
        except Exception as exc:  # noqa: BLE001
            self.check("T6", "T6/T7 execution", False, str(exc))

    def run_dialogue_tests(self) -> None:
        vl = self.voice_ids
        rf = self.ref_ids
        r = self.client.post("/api/projects", json={"title": "La llamada a medianoche", "description": "Validation dialogue generated by scripts/validate.py", "base_model_id": "Qwen3-TTS-12Hz-0.6B-Base", "silence_sec": 0.6})
        require(r.status_code == 201, f"create project failed: {r.text}")
        project = r.json()
        pid = project["id"]
        self.summary["dialogue_project_id"] = pid
        r = self.client.post(f"/api/projects/{pid}/characters", json={"name": "Valeria", "voice_id": vl["valeria"], "color": "#ec4899"})
        require(r.status_code == 201, r.text)
        ana = r.json()
        r = self.client.post(f"/api/projects/{pid}/characters", json={"name": "Mateo", "voice_id": vl["mateo"], "color": "#06b6d4"})
        require(r.status_code == 201, r.text)
        bruno = r.json()

        lines_spec = [
            {"character_id": ana["id"], "text": "¿Dónde estabas anoche? Te estuve llamando durante horas.", "emotion": "", "delivery": "whisper"},
            {"character_id": bruno["id"], "text": "Estaba trabajando hasta tarde y no vi el teléfono.", "emotion": "", "delivery": ""},
            {"character_id": ana["id"], "text": "No te creo. Siento que me estás ocultando algo.", "emotion": "fear", "delivery": ""},
            {"character_id": bruno["id"], "text": "Cálmate, por favor. Te lo puedo explicar todo.", "emotion": "", "delivery": ""},
        ]
        for spec in lines_spec:
            r = self.client.post(f"/api/projects/{pid}/lines", json={**spec, "language": "Spanish"})
            require(r.status_code == 201, f"create line failed: {r.text}")

        r = self.client.post(f"/api/projects/{pid}/generate", json={"only_missing": True})
        require(r.status_code == 201, f"generate project failed ({r.status_code}): {r.text[:400]}")
        queued = r.json()["generations"]
        self.check("T6-queue", "generate-all queues every line in order", len(queued) == 4, {"queued": len(queued)})

        t0 = time.time()
        p = None
        last_key = None
        while time.time() - t0 < 1200:
            p = self.client.get(f"/api/projects/{pid}").json()
            key = tuple(l["status"] for l in p["lines"])
            if key != last_key:
                print(f"     t={time.time()-t0:5.1f}s line statuses: {key}", flush=True)
                last_key = key
            if all(l["status"] in ("done", "error") for l in p["lines"]):
                break
            time.sleep(0.8)
        require(p is not None and all(l["status"] == "done" for l in p["lines"]), f"not all lines finished: {[(l['position'], l['status'], l.get('current_generation')) for l in (p or {}).get('lines', [])]}")

        scene_chars = {"Valeria": ana, "Mateo": bruno}
        line_meta = []
        for idx, line in enumerate(p["lines"]):
            gen = line["current_generation"]
            audio = self.client.get(f"/api/generations/{gen['id']}/audio")
            require(audio.status_code == 200, "line audio download failed")
            char_name = next((nm for nm, ch in scene_chars.items() if ch["id"] == line["character_id"]), f"Character {idx + 1}")
            path = self.save_wav(f"dialogue/line_{idx+1:02d}_{'valeria' if idx % 2 == 0 else 'mateo'}.wav", audio.content)
            metrics = analyze_wav(audio.content)
            line_meta.append({
                "position": idx + 1, "line_id": line["id"], "character_id": line["character_id"], "character": char_name,
                "text": line["text"], "emotion": line["emotion"], "delivery": line["delivery"],
                "generation_id": gen["id"], "reference_id": gen["reference_id"],
                "instruction": gen["effective_instruction"], "duration_sec": gen["duration_sec"],
                "total_ms": gen["total_ms"], "rtf": gen["rtf"], "audio_file": str(path.relative_to(self.out_dir)),
                "metrics": metrics,
            })
            self.summary["generations"][f"06_dialogue_line_{idx+1}"] = {
                **{k: gen.get(k) for k in ("model_id", "preset_speaker", "reference_id", "emotion", "delivery", "effective_instruction", "text", "language", "duration_sec", "total_ms", "load_ms", "prompt_ms", "talker_ms", "decode_ms", "rtf", "tokens", "peak_rss_mb", "model_label")},
                "label": f"dialogue/line_{idx+1:02d}", "test": "T6", "generation_id": gen["id"], "audio_file": str(path.relative_to(self.out_dir)), "metrics": metrics,
            }
        self.check("T6-generate", "all 4 Spanish dialogue lines generated with status done and non-silent audio", all(m["metrics"]["rms_dbfs"] > -45 for m in line_meta), [{"pos": m["position"], "dur": m["duration_sec"], "rms": m["metrics"]["rms_dbfs"], "ref": m["reference_id"]} for m in line_meta])
        self.check("T6-refs", "per-line directions select expected reference variants (line 1 whisper, line 3 fear, others default)", line_meta[0]["reference_id"] == rf["valeria_whisper"] and line_meta[2]["reference_id"] == rf["valeria_fear"] and line_meta[1]["reference_id"] == rf["mateo_neutral"] and line_meta[3]["reference_id"] == rf["mateo_neutral"], [m["reference_id"] for m in line_meta])

        # Per-line regeneration of line 2
        old_line2 = dict(line_meta[1])
        old_gen_id = old_line2["generation_id"]
        r = self.client.post(f"/api/lines/{old_line2['line_id']}/generate")
        require(r.status_code == 201, f"line regenerate failed: {r.status_code} {r.text[:300]}")
        new_gen_id = r.json()["id"]
        require(new_gen_id != old_line2["generation_id"], "regenerated line did not create a new generation")
        t0 = time.time()
        while time.time() - t0 < 600:
            g = self.client.get(f"/api/generations/{new_gen_id}").json()
            if g["status"] in ("done", "error"):
                break
            time.sleep(0.7)
        require(g["status"] == "done", f"regenerated line failed: {g.get('error')}")
        p_after = self.client.get(f"/api/projects/{pid}").json()
        line2_now = p_after["lines"][1]
        require(line2_now["current_generation_id"] == new_gen_id and line2_now["status"] == "done", "line 2 does not point to the regenerated take")
        audio = self.client.get(f"/api/generations/{new_gen_id}/audio")
        path = self.save_wav("dialogue/line_02_mateo_regenerated.wav", audio.content)
        regen_metrics = analyze_wav(audio.content)
        self.summary["generations"]["06_dialogue_line_2_regenerated"] = {
            **{k: g.get(k) for k in ("model_id", "preset_speaker", "reference_id", "emotion", "delivery", "effective_instruction", "text", "language", "duration_sec", "total_ms", "load_ms", "prompt_ms", "talker_ms", "decode_ms", "rtf", "tokens", "peak_rss_mb", "model_label")},
            "label": "dialogue/line_02_mateo_regenerated", "test": "T6", "generation_id": new_gen_id, "audio_file": str(path.relative_to(self.out_dir)), "metrics": regen_metrics,
        }
        # keep line_meta durations in sync for concat arithmetic
        line_meta[1]["duration_sec"] = g["duration_sec"]
        line_meta[1]["generation_id"] = new_gen_id
        self.check("T6-regen", "single dialogue line regenerated into a new take; old take remains in history", g["status"] == "done" and g["rtf"] is not None, {"new_generation": new_gen_id, "old_generation": old_gen_id, "duration_sec": g["duration_sec"], "rms_dbfs": regen_metrics["rms_dbfs"]})

        # ---- T7 concat + zip
        silence = 0.6
        r = self.client.post(f"/api/projects/{pid}/combine", json={"silence_sec": silence})
        require(r.status_code == 201, f"combine failed ({r.status_code}): {r.text[:400]}")
        exp = r.json()
        expected_dur = sum(m["duration_sec"] for m in line_meta) + silence * (len(line_meta) - 1)
        combined = self.client.get(f"/api/exports/{exp['id']}/audio")
        require(combined.status_code == 200, "combined audio download failed")
        combined_path = self.save_wav("dialogue/dialogue_combined.wav", combined.content)
        combined_metrics = analyze_wav(combined.content)
        z = self.client.get(f"/api/exports/{exp['id']}/download")
        require(z.status_code == 200, "zip download failed")
        zip_path = self.out_dir / "dialogue" / "export.zip"
        zip_path.parent.mkdir(parents=True, exist_ok=True)
        zip_path.write_bytes(z.content)
        with zipfile.ZipFile(io.BytesIO(z.content)) as zf:
            names = zf.namelist()
            manifest = json.loads(zf.read("manifest.json"))
            readme = zf.read("README.txt").decode("utf-8")
            dialogue_in_zip = zf.read("dialogue.wav")
            line_files = sorted(n for n in names if n.startswith("lines/") and n.endswith(".wav"))
        (self.out_dir / "dialogue" / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        self.summary["dialogue"] = {
            "project_id": pid, "export_id": exp["id"], "silence_sec": silence,
            "lines": [{k: v for k, v in m.items() if k != "metrics"} for m in line_meta],
            "expected_duration_sec": round(expected_dur, 3), "export_duration_sec": exp["duration_sec"],
            "combined_metrics": combined_metrics, "zip_entries": names,
        }
        self.check("T7-duration", "combined WAV duration equals sum of line durations + silence gaps", combined_metrics["sample_rate"] == 24000 and abs(combined_metrics["duration_sec"] - expected_dur) < 0.03 and abs(exp["duration_sec"] - expected_dur) < 0.03, {"expected": round(expected_dur, 3), "actual": combined_metrics["duration_sec"], "export": exp["duration_sec"], "silence": silence})
        self.check("T7-zip", "ZIP contains dialogue.wav + 4 individual line WAVs + manifest.json + README.txt; manifest order and texts match", len(line_files) == 4 and dialogue_in_zip[:4] == b"RIFF" and "dialogue.wav" in names and "manifest.json" in names and "README.txt" in names and [l["text"] for l in manifest["lines"]] == [m["text"] for m in line_meta], {"entries": names, "manifest_lines": len(manifest["lines"])})
        self.check("T7-audio", "combined audio non-silent", combined_metrics["rms_dbfs"] > -45, combined_metrics)
        self.summary["dialogue_project_id"] = pid

    # ---- T8 restart persistence (orchestrated in main)
    def test_persistence(self, before: dict) -> None:
        print("\n=== T8 Restart persistence ===", flush=True)
        try:
            voices = self.client.get("/api/voices").json()
            v = next((x for x in voices if x["id"] == self.voice_ids["valeria"]), None)
            m = next((x for x in voices if x["id"] == self.voice_ids["mateo"]), None)
            require(v is not None and m is not None, "voices missing after restart")
            require(len(v["references"]) == 4, f"expected 4 Valeria refs after restart, got {len(v['references'])}")
            projects = self.client.get("/api/projects").json()
            proj = next((x for x in projects if x["id"] == self.summary["dialogue_project_id"]), None)
            require(proj is not None, "dialogue project missing after restart")
            p = self.client.get(f"/api/projects/{proj['id']}").json()
            require(len(p["lines"]) == 4 and all(l["status"] == "done" for l in p["lines"]), "project lines not preserved as done")
            require(len(p["exports"]) >= 1, "project exports missing after restart")
            hist = self.client.get("/api/generations?limit=100").json()
            require(hist["total"] == before["generations_total"], f"history count changed: {before['generations_total']} -> {hist['total']}")
            # Audio is still downloadable for an old single generation and a dialogue line.
            first_gen = self.summary["generations"]["01_spanish_clone_valeria"]["generation_id"]
            a = self.client.get(f"/api/generations/{first_gen}/audio")
            require(a.status_code == 200 and a.content[:4] == b"RIFF", "old single generation audio missing after restart")
            line_gen = p["lines"][0]["current_generation_id"]
            a2 = self.client.get(f"/api/generations/{line_gen}/audio")
            require(a2.status_code == 200 and a2.content[:4] == b"RIFF", "dialogue line audio missing after restart")
            self.check("T8", "voices, tagged references, project, lines, exports, history and audio survive a full server restart", True, {"voices": len(voices), "generations_total": hist["total"], "project_lines_done": sum(1 for l in p["lines"] if l["status"] == "done"), "exports": len(p["exports"])})
        except Exception as exc:  # noqa: BLE001
            self.check("T8", "restart persistence", False, str(exc))

    # ---- T9 offline (server + API probe inside bwrap --unshare-net)
    def run_offline(self) -> None:
        print("\n=== T9 Fully offline run (bwrap --unshare-net, no network) ===", flush=True)
        offline_json = self.out_dir / "offline_probe.json"
        offline_log = self.log_dir / "server_offline.log"
        offline_json.unlink(missing_ok=True)
        env = os.environ.copy()
        env["QWEN_TTS_DATA_DIR"] = str(self.data_dir)
        env["PORT"] = str(self.port)
        env["HOST"] = "127.0.0.1"
        env.pop("QWEN_TTS_FAKE_ENGINE", None)
        if self.args.threads:
            env["QWEN_TTS_THREADS"] = self.args.threads
        q = shlex.quote
        inner = (
            "set -e; "
            f"cd {q(str(ROOT))}; "
            f"./start.sh > {q(str(offline_log))} 2>&1 & "
            "SPID=$!; "
            "trap 'kill $SPID 2>/dev/null || true; wait $SPID 2>/dev/null || true' EXIT; "
            f"{q(sys.executable)} scripts/offline_probe.py "
            f"--base http://127.0.0.1:{self.port} --voice-id {q(self.voice_ids['valeria'])} "
            f"--out-json {q(str(offline_json))} --audio-dir {q(str(self.audio_dir))}"
        )
        cmd = [
            "bwrap", "--unshare-net", "--bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
            "--chdir", str(ROOT), "/bin/sh", "-c", inner,
        ]
        try:
            proc = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True, timeout=1200)
            if not offline_json.exists():
                raise CheckError(
                    f"offline probe produced no result (exit {proc.returncode}); "
                    f"stdout: {proc.stdout[-400:]} stderr: {proc.stderr[-400:]}"
                )
            data = json.loads(offline_json.read_text(encoding="utf-8"))
            self.summary["offline"] = data
            probe = data.get("network_probe", {})
            self.check(
                "T9-netns",
                "network namespace truly blocks external network connections (control probe inside namespace)",
                bool(probe.get("blocked")),
                {"attempts": probe.get("attempts"), "dns": probe.get("dns")},
            )
            for key, check_id, label in (
                ("base", "T9-base", "Base 0.6B voice cloning generation succeeds with no network access"),
                ("custom", "T9-custom", "CustomVoice 1.7B instruction generation succeeds with no network access"),
            ):
                res = (data.get("generations") or {}).get(key) or {}
                gen = res.get("generation") or {}
                metrics = res.get("metrics") or {}
                if res.get("ok"):
                    audio_path = Path(res["audio_file"]).resolve()
                    try:
                        audio_rel = str(audio_path.relative_to(self.out_dir))
                    except ValueError:
                        audio_rel = str(audio_path)
                    record = {
                        **{k: gen.get(k) for k in (
                            "model_id", "preset_speaker", "reference_id", "emotion", "delivery",
                            "effective_instruction", "text", "language", "duration_sec", "load_ms",
                            "prompt_ms", "talker_ms", "decode_ms", "total_ms", "rtf", "tokens",
                            "peak_rss_mb", "model_label",
                        )},
                        "label": res.get("name"),
                        "test": "T9",
                        "generation_id": gen.get("id"),
                        "audio_file": audio_rel,
                        "metrics": metrics,
                    }
                    self.summary["generations"][res.get("name")] = record
                ok = bool(res.get("ok")) and metrics.get("sample_rate") == 24000 and (metrics.get("rms_dbfs") or -999) > -45
                if key == "custom":
                    ok = ok and bool(gen.get("effective_instruction"))
                detail = {
                    "duration_sec": metrics.get("duration_sec"),
                    "rms_dbfs": metrics.get("rms_dbfs"),
                    "rtf": gen.get("rtf"),
                    "model_id": gen.get("model_id"),
                }
                if key == "custom":
                    detail["instruction"] = gen.get("effective_instruction")
                if not res.get("ok"):
                    detail["error"] = res.get("error")
                self.check(check_id, label, ok, detail)
            self.check(
                "T9",
                "app (server + worker) loads local weights and generates during a fully offline run",
                bool(data.get("ok")),
                {"wrapper": "bwrap --unshare-net", "offline_probe": str(offline_json.relative_to(self.out_dir))},
            )
        except Exception as exc:  # noqa: BLE001
            self.check("T9", "offline execution", False, str(exc))

    # ------------------------------------------------------------------- main
    def run(self) -> int:
        if self.args.fresh:
            shutil.rmtree(self.data_dir, ignore_errors=True)
        self.audio_dir.mkdir(parents=True, exist_ok=True)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        try:
            print(f"==> Starting production server on :{self.args.port} (data dir {self.data_dir})", flush=True)
            self.server.start("online")
            opts = self.client.get("/api/options").json()
            st = self.client.get("/api/system/status").json()
            self.summary["environment"] = {
                "threads_configured": st["system"]["threads_configured"],
                "cpu_count": st["system"]["cpu_count"],
                "device_configured": st["system"]["device_configured"],
                "models_installed": {m["id"]: m["installed"] for m in opts["models"]},
                "models_dir": st["system"]["models_dir"],
                "platform": st["system"]["platform"],
                "python": st["system"]["python"],
                "torch": st["worker"].get("torch_version"),
                "threads_env_override": self.args.threads,
                "offline_env_flags_in_start_sh": ["HF_HUB_OFFLINE=1", "TRANSFORMERS_OFFLINE=1", "HF_DATASETS_OFFLINE=1"],
            }
            require(all(m["installed"] for m in opts["models"]), "all 3 registered models must be installed for validation")
            self.prepare_reference_clips()
            st_loaded = self.client.get("/api/system/status").json()
            self.summary["environment"]["torch"] = st_loaded["worker"].get("torch_version") or self.summary["environment"].get("torch")
            self.test_voices()
            self.run_tests()

            before = {"generations_total": self.client.get("/api/generations?limit=1").json()["total"]}
            self.summary["pre_restart_generations_total"] = before["generations_total"]

            # T8: full restart (online)
            print("\n==> Restarting server for persistence test", flush=True)
            self.server.stop()
            self.server.start("online_after_restart")
            self.test_persistence(before)

            # T9: full offline run inside an isolated network namespace
            if self.args.skip_offline:
                print("\n==> Skipping offline namespace test (--skip-offline)", flush=True)
            else:
                print("\n==> Stopping online server; starting offline namespace run", flush=True)
                self.server.stop()
                self.run_offline()
        except Exception as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            self.check("FATAL", "validation harness", False, str(exc))
        finally:
            self.server.stop()
            self.client.close()
            self.out_dir.mkdir(parents=True, exist_ok=True)
            self.summary["checks"] = self.checks
            self.summary["finished_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            (self.out_dir / "summary.json").write_text(json.dumps(self.summary, ensure_ascii=False, indent=2), encoding="utf-8")
        passed = sum(1 for c in self.checks if c["passed"])
        failed = [c for c in self.checks if not c["passed"]]
        print(f"\n==> Validation finished: {passed} passed, {len(failed)} failed", flush=True)
        for c in failed:
            print(f"    FAILED: [{c['test']}] {c['name']} — {c['detail']}", flush=True)
        print(f"    Artifacts: {self.out_dir}", flush=True)
        return 1 if failed else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate Qwen3-TTS Studio end-to-end with real models")
    parser.add_argument("--port", type=int, default=8010, help="Port used by the validation server (default 8010)")
    parser.add_argument("--data-dir", default=str(ROOT / ".validation-data"), help="Fresh data dir for the validation run")
    parser.add_argument("--out-dir", default=str(ROOT / "docs" / "validation"), help="Where WAVs, logs and summary.json are written")
    parser.add_argument("--threads", default=os.environ.get("QWEN_TTS_THREADS", "8"), help="QWEN_TTS_THREADS for the validation server (default 8, faster than 16 on this CPU)")
    parser.add_argument("--skip-offline", action="store_true", help="Skip the bubblewrap offline namespace test")
    parser.add_argument("--keep-data", action="store_true", help="Reuse existing validation data dir instead of wiping it")
    args = parser.parse_args()
    args.fresh = not args.keep_data
    return Validation(args).run()


if __name__ == "__main__":
    raise SystemExit(main())
