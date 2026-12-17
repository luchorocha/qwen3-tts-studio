#!/usr/bin/env python3
"""Offline probe run INSIDE a network-isolated namespace (bwrap --unshare-net).

Called by scripts/validate.py. Assumes the app is already listening on --base
inside the same network namespace and that the namespace has no external
connectivity. Performs a network-block control probe, then generates one Base
0.6B voice-cloning line and one CustomVoice 1.7B instructed line via the HTTP
API, saves WAVs + metrics, and writes a JSON result file.

Exits 0 only if the network is genuinely blocked and both generations succeed.
"""
from __future__ import annotations

import argparse
import json
import socket
import sys
import time
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from validate import analyze_wav  # noqa: E402


def network_blocked() -> dict:
    attempts = []
    for host, port in (("1.1.1.1", 80), ("8.8.8.8", 53), ("9.9.9.9", 443)):
        try:
            s = socket.create_connection((host, port), timeout=2)
            s.close()
            attempts.append({"host": host, "port": port, "reachable": True})
        except OSError as exc:
            attempts.append({"host": host, "port": port, "reachable": False, "error": type(exc).__name__})
    # DNS must also fail without network.
    try:
        socket.getaddrinfo("huggingface.co", 443)
        dns = "resolved"
    except OSError as exc:
        dns = f"blocked ({type(exc).__name__})"
    return {"attempts": attempts, "dns": dns, "blocked": all(not a["reachable"] for a in attempts)}


def run_generation(client: httpx.Client, payload: dict, name: str, audio_dir: Path, timeout: float = 600.0) -> dict:
    r = client.post("/api/generations", json=payload)
    if r.status_code != 201:
        return {"name": name, "ok": False, "error": f"POST failed {r.status_code}: {r.text[:300]}"}
    gen = r.json()
    t0 = time.time()
    while time.time() - t0 < timeout:
        g = client.get(f"/api/generations/{gen['id']}").json()
        if g["status"] in ("done", "error"):
            break
        time.sleep(0.6)
    else:
        return {"name": name, "ok": False, "error": f"timeout after {timeout}s"}
    if g["status"] != "done":
        return {"name": name, "ok": False, "error": g.get("error") or "generation failed", "generation": g}
    audio = client.get(f"/api/generations/{g['id']}/audio")
    if audio.status_code != 200 or audio.content[:4] != b"RIFF":
        return {"name": name, "ok": False, "error": f"audio download failed ({audio.status_code})"}
    path = audio_dir / f"{name}.wav"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(audio.content)
    metrics = analyze_wav(audio.content)
    return {
        "name": name,
        "ok": True,
        "generation": {
            k: g.get(k)
            for k in (
                "id", "model_id", "model_label", "preset_speaker", "reference_id", "emotion", "delivery",
                "effective_instruction", "text", "language", "duration_sec", "total_ms", "load_ms",
                "prompt_ms", "talker_ms", "decode_ms", "rtf", "tokens", "peak_rss_mb", "status",
            )
        },
        "metrics": metrics,
        "audio_file": str(path),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8010")
    parser.add_argument("--voice-id", required=True)
    parser.add_argument("--out-json", required=True)
    parser.add_argument("--audio-dir", required=True)
    args = parser.parse_args()

    out_path = Path(args.out_json)
    audio_dir = Path(args.audio_dir)
    result: dict = {"network_probe": network_blocked(), "generations": {}, "ok": False}
    client = httpx.Client(base_url=args.base, timeout=120, trust_env=False)
    try:
        # Wait for the server that is being started in parallel inside this namespace.
        health = None
        deadline = time.time() + 90
        while time.time() < deadline:
            try:
                r = client.get("/api/health")
                if r.status_code == 200 and r.json().get("worker_alive"):
                    health = r.json()
                    break
            except Exception:
                pass
            time.sleep(0.5)
        if health is None:
            result["error"] = "server did not become healthy inside network namespace"
        else:
            st = client.get("/api/system/status").json()
            opts = client.get("/api/options").json()
            result["environment"] = {
                "models_installed": {m["id"]: m["installed"] for m in opts["models"]},
                "threads_configured": st["system"].get("threads_configured"),
                "cpu_count": st["system"].get("cpu_count"),
                "models_dir": st["system"].get("models_dir"),
            }
            result["generations"]["base"] = run_generation(
                client,
                {
                    "voice_id": args.voice_id,
                    "model_id": "Qwen3-TTS-12Hz-0.6B-Base",
                    "text": "Esta frase se generó sin conexión a internet.",
                    "language": "Spanish",
                },
                "09_offline_base_clone",
                audio_dir,
            )
            result["generations"]["custom"] = run_generation(
                client,
                {
                    "preset_speaker": "Serena",
                    "model_id": "Qwen3-TTS-12Hz-1.7B-CustomVoice",
                    "text": "También funciono completamente sin conexión.",
                    "language": "Spanish",
                    "emotion": "calm",
                },
                "09_offline_custom_voice",
                audio_dir,
            )
            result["ok"] = (
                result["network_probe"]["blocked"]
                and result["generations"]["base"].get("ok", False)
                and result["generations"]["custom"].get("ok", False)
            )
    except Exception as exc:  # noqa: BLE001
        result["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        client.close()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"ok": result["ok"], "network_blocked": result["network_probe"]["blocked"]}), flush=True)
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
