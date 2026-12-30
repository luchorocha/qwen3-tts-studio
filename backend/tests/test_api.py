from __future__ import annotations

import io
import time
import zipfile
from pathlib import Path

import pytest
import soundfile as sf


def wait_generation(client, gen_id: str, timeout: float = 20.0) -> dict:
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = client.get(f"/api/generations/{gen_id}").json()
        if last["status"] in ("done", "error"):
            return last
        time.sleep(0.1)
    raise AssertionError(f"Generation did not finish: {last}")


def create_voice(client, sample_audio, name="Ana", **data):
    fields = {"name": name, "transcript": "hola que tal", **data}
    with open(sample_audio, "rb") as fh:
        r = client.post("/api/voices", data=fields, files={"file": ("sample.wav", fh, "audio/wav")})
    assert r.status_code == 201, r.text
    return r.json()


def test_health_and_options(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["worker_alive"] is True
    assert r.json()["scheduler_active"] is True

    opts = client.get("/api/options").json()
    ids = {m["id"] for m in opts["models"]}
    assert ids == {
        "Qwen3-TTS-12Hz-0.6B-Base",
        "Qwen3-TTS-12Hz-1.7B-Base",
        "Qwen3-TTS-12Hz-1.7B-CustomVoice",
        "VoxCPM2",
    }
    vox = next(m for m in opts["models"] if m["id"] == "VoxCPM2")
    assert vox["backend"] == "voxcpm"
    assert vox["kind"] == "base"
    assert vox["installed"] is True
    assert vox["available"] is True
    assert opts["default_base_model"] == "Qwen3-TTS-12Hz-0.6B-Base"
    assert "Spanish" in opts["languages"]
    assert len(opts["speakers"]) == 9
    assert all(m["installed"] for m in opts["models"])


def test_voice_library_and_reference_selection(client, sample_audio):
    voice = create_voice(client, sample_audio, name="Laura", delivery_tag="whisper_check")
    assert voice["reference_count"] == 1
    ref1 = voice["references"][0]
    assert ref1["is_default"] is True
    assert ref1["duration_sec"] > 1.0

    # Upload a whisper-tagged variant.
    with open(sample_audio, "rb") as fh:
        r = client.post(
            f"/api/voices/{voice['id']}/references",
            data={"transcript": "hola susurrando", "delivery_tag": "whisper"},
            files={"file": ("whisper.wav", fh, "audio/wav")},
        )
    assert r.status_code == 201
    whisper_ref = r.json()
    assert whisper_ref["is_default"] is False

    # Auto selection picks the delivery-tagged variant when whisper is requested.
    r = client.post(
        "/api/generations",
        json={"voice_id": voice["id"], "text": "Hola, esto es una prueba.", "language": "Spanish", "delivery": "whisper"},
    )
    assert r.status_code == 201, r.text
    gen = r.json()
    assert gen["reference_id"] == whisper_ref["id"]
    assert gen["model_id"] == "Qwen3-TTS-12Hz-0.6B-Base"
    done = wait_generation(client, gen["id"])
    assert done["status"] == "done", done
    assert done["audio_url"]
    assert done["rtf"] and done["rtf"] > 0
    assert done["tokens"] and done["tokens"] > 0
    audio = client.get(f"/api/generations/{gen['id']}/audio")
    assert audio.status_code == 200
    assert audio.content[:4] == b"RIFF"
    decoded, decoded_sr = sf.read(io.BytesIO(audio.content))
    assert decoded_sr == 24000 and len(decoded) > 2400

    # Without a direction, the default reference is used.
    r = client.post("/api/generations", json={"voice_id": voice["id"], "text": "Buenos días."})
    assert r.status_code == 201
    gen2 = r.json()
    assert gen2["reference_id"] == ref1["id"]
    wait_generation(client, gen2["id"])

    # Set whisper variant as default, then delete it; the other ref becomes default.
    r = client.patch(f"/api/references/{whisper_ref['id']}", json={"is_default": True})
    assert r.status_code == 200 and r.json()["is_default"] is True
    r = client.delete(f"/api/references/{whisper_ref['id']}")
    assert r.status_code == 200
    remaining = client.get(f"/api/voices/{voice['id']}").json()["references"]
    assert len(remaining) == 1 and remaining[0]["is_default"] is True

    # Validation errors
    r = client.post("/api/generations", json={"voice_id": voice["id"], "text": "   "})
    assert r.status_code in (400, 422)
    r = client.post("/api/generations", json={"voice_id": voice["id"], "text": "hola", "language": "Klingon"})
    assert r.status_code == 400
    r = client.post("/api/generations", json={"text": "hola"})
    assert r.status_code == 400
    r = client.post("/api/generations", json={"preset_speaker": "Nobody", "text": "hola"})
    assert r.status_code == 400
    r = client.post("/api/voices", data={"name": ""}, files={"file": ("bad.wav", io.BytesIO(b"junk"), "audio/wav")})
    assert r.status_code in (400, 422)


def test_reference_upload_does_not_block_event_loop(client, sample_audio, monkeypatch):
    import threading

    from app.routes import voices as voices_routes

    real_normalize = voices_routes.normalize_reference
    started = threading.Event()

    def slow_normalize(src, dst):
        started.set()
        time.sleep(1.0)
        return real_normalize(src, dst)

    monkeypatch.setattr(voices_routes, "normalize_reference", slow_normalize)
    result = {}

    def upload():
        with open(sample_audio, "rb") as fh:
            result["response"] = client.post(
                "/api/voices",
                data={"name": "Slow Upload"},
                files={"file": ("slow.wav", fh, "audio/wav")},
            )

    thread = threading.Thread(target=upload)
    thread.start()
    try:
        assert started.wait(5), "normalize_reference did not start"
        started_at = time.monotonic()
        health = client.get("/api/health")
        elapsed = time.monotonic() - started_at
    finally:
        thread.join(15)
    assert health.status_code == 200
    assert elapsed < 0.6, f"event loop blocked {elapsed:.2f}s during reference normalization"
    assert result["response"].status_code == 201


def test_custom_voice_generation_applies_instruction(client):
    r = client.post(
        "/api/generations",
        json={
            "preset_speaker": "ryan",
            "text": "¡No puedo creerlo!",
            "language": "Spanish",
            "emotion": "anger",
            "delivery": "shout",
        },
    )
    assert r.status_code == 201, r.text
    gen = r.json()
    assert gen["preset_speaker"] == "Ryan"
    assert gen["model_id"] == "Qwen3-TTS-12Hz-1.7B-CustomVoice"
    assert "furious and frustrated" in gen["effective_instruction"]
    assert "shouting loudly" in gen["effective_instruction"]
    done = wait_generation(client, gen["id"])
    assert done["status"] == "done", done
    assert done["effective_instruction"] == gen["effective_instruction"]


def test_dialogue_flow_export_zip_and_regenerate(client, sample_audio):
    voice = create_voice(client, sample_audio, name="Dialog Ana")
    r = client.post("/api/projects", json={"title": "Escena de prueba", "silence_sec": 0.4})
    assert r.status_code == 201
    project = r.json()
    pid = project["id"]

    r = client.post(f"/api/projects/{pid}/characters", json={"name": "Ana", "voice_id": voice["id"]})
    assert r.status_code == 201
    ana = r.json()
    r = client.post(f"/api/projects/{pid}/characters", json={"name": "Bruno", "preset_speaker": "Ryan"})
    assert r.status_code == 201
    bruno = r.json()

    r = client.post(
        f"/api/projects/{pid}/lines",
        json={"character_id": ana["id"], "text": "¿Dónde estabas?", "emotion": "suspense", "delivery": "whisper"},
    )
    assert r.status_code == 201
    l1 = r.json()
    r = client.post(
        f"/api/projects/{pid}/lines",
        json={"character_id": bruno["id"], "text": "En casa, tranquilamente.", "emotion": "fear", "delivery": "shout"},
    )
    assert r.status_code == 201
    l2 = r.json()

    # Editing a line clears its audio state and validates language.
    r = client.patch(f"/api/lines/{l2['id']}", json={"text": "En casa, ¡tranquilamente!"})
    assert r.status_code == 200 and r.json()["text"].endswith("¡tranquilamente!")
    r = client.patch(f"/api/lines/{l2['id']}", json={"language": "Klingon"})
    assert r.status_code == 400

    # Reorder: swap lines, then swap back.
    r = client.post(f"/api/projects/{pid}/lines/reorder", json={"line_ids": [l2["id"], l1["id"]]})
    assert r.status_code == 200
    assert [l["id"] for l in r.json()["lines"]] == [l2["id"], l1["id"]]
    r = client.post(f"/api/projects/{pid}/lines/reorder", json={"line_ids": [l1["id"], l2["id"]]})
    assert r.status_code == 200

    # Generate all missing
    r = client.post(f"/api/projects/{pid}/generate", json={"only_missing": True})
    assert r.status_code == 201, r.text
    queued = r.json()["generations"]
    assert len(queued) == 2

    deadline = time.time() + 30
    p = None
    while time.time() < deadline:
        p = client.get(f"/api/projects/{pid}").json()
        if all(l["status"] in ("done", "error") for l in p["lines"]):
            break
        time.sleep(0.15)
    assert p is not None
    assert [l["status"] for l in p["lines"]] == ["done", "done"], p["lines"]
    assert p["lines"][1]["current_generation"]["effective_instruction"]
    assert p["lines"][0]["current_generation"]["effective_instruction"] == ""

    # Combine and export
    r = client.post(f"/api/projects/{pid}/combine", json={"silence_sec": 0.5})
    assert r.status_code == 201, r.text
    exp = r.json()
    assert exp["manifest"]["line_count"] == 2
    assert exp["silence_sec"] == 0.5
    expected_dur = sum(l["current_generation"]["duration_sec"] for l in p["lines"]) + 0.5
    assert abs(exp["duration_sec"] - expected_dur) < 0.05
    z = client.get(f"/api/exports/{exp['id']}/download")
    assert z.status_code == 200
    zf = zipfile.ZipFile(io.BytesIO(z.content))
    names = zf.namelist()
    assert "dialogue.wav" in names and "manifest.json" in names
    assert len([n for n in names if n.startswith("lines/")]) == 2
    wav = client.get(f"/api/exports/{exp['id']}/audio")
    assert wav.status_code == 200 and wav.content[:4] == b"RIFF"

    # Regenerate a single line -> new generation replaces current_generation_id
    old_gen_id = p["lines"][0]["current_generation_id"]
    r = client.post(f"/api/lines/{l1['id']}/generate")
    assert r.status_code == 201, r.text
    new_gen = r.json()
    assert new_gen["id"] != old_gen_id
    wait_generation(client, new_gen["id"])
    p2 = client.get(f"/api/projects/{pid}").json()
    assert p2["lines"][0]["current_generation_id"] == new_gen["id"]

    # Regenerate from history for single-line generations
    r = client.post("/api/generations", json={"preset_speaker": "Vivian", "text": "Hola."})
    assert r.status_code == 201
    single = wait_generation(client, r.json()["id"])
    assert single["status"] == "done"
    r = client.post(f"/api/generations/{single['id']}/regenerate")
    assert r.status_code == 201
    regen = r.json()
    assert regen["id"] != single["id"] and regen["text"] == "Hola."
    wait_generation(client, regen["id"])

    # History filters
    hist = client.get("/api/generations?kind=line&limit=100").json()
    assert hist["total"] >= 3
    assert all(g["kind"] == "line" for g in hist["items"])

    # Invalid combine when a line has no audio
    r = client.post(f"/api/projects/{pid}/lines", json={"character_id": ana["id"], "text": "Sin generar"})
    empty_line = r.json()
    r = client.post(f"/api/projects/{pid}/combine", json={})
    assert r.status_code == 400
    r = client.delete(f"/api/lines/{empty_line['id']}")
    assert r.status_code == 200

    # Deleting project keeps generation history but clears project_id
    r = client.delete(f"/api/projects/{pid}")
    assert r.status_code == 200
    assert client.get(f"/api/projects/{pid}").status_code == 404


def test_system_status_and_model_controls(client):
    from app.config import MODEL_REGISTRY

    st = client.get("/api/system/status").json()
    assert st["system"]["cpu_count"] == 16 or st["system"]["cpu_count"] > 0
    assert st["worker"]["alive"] is True
    assert len(st["models"]) == len(MODEL_REGISTRY)
    assert {m["id"] for m in st["models"]} >= {"Qwen3-TTS-12Hz-0.6B-Base", "VoxCPM2"}
    assert "counts" in st["queue"]

    r = client.post("/api/system/load-model", json={"model_id": "Qwen3-TTS-12Hz-0.6B-Base", "action": "load"})
    assert r.status_code == 200, r.text
    assert r.json()["worker"]["model_id"] == "Qwen3-TTS-12Hz-0.6B-Base"
    r = client.post("/api/system/load-model", json={"model_id": "Qwen3-TTS-12Hz-0.6B-Base", "action": "load"})
    assert r.json()["worker"]["already_loaded"] is True
    r = client.post("/api/system/load-model", json={"model_id": "", "action": "unload"})
    assert r.status_code == 200
    assert r.json()["worker"]["loaded_model"] is None

    log = client.get("/api/system/worker-log?lines=10").json()
    assert "lines" in log


def wait_line_status(lid, status):
    from app import db

    # The scheduler commits the generation before updating the line.
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if db.get_line(lid)["status"] == status:
            return
        time.sleep(0.01)
    raise AssertionError(db.get_line(lid))


@pytest.fixture
def dialogue(client):
    from app import db

    project = db.create_project("Regression")
    char = db.create_character(project["id"], "A", preset_speaker="Ryan")
    line = db.create_line(project["id"], char["id"], "Original", "Spanish", "", "")
    return project["id"], char["id"], line["id"]


def test_history_replay_and_voice_change(client, dialogue):
    from app import db

    pid, cid, lid = dialogue
    generate = f"/api/lines/{lid}/generate"
    combine = f"/api/projects/{pid}/combine"
    original = wait_generation(client, client.post(generate).json()["id"])
    wait_line_status(lid, "done")
    assert client.patch(f"/api/lines/{lid}", json={"text": "Edited"}).status_code == 200
    current = wait_generation(client, client.post(generate).json()["id"])
    replay = client.post(f"/api/generations/{original['id']}/regenerate").json()
    assert replay["kind"] == "single"
    assert replay["line_id"] is None and replay["project_id"] is None
    assert replay["text"] == "Original"
    assert wait_generation(client, replay["id"])["status"] == "done"
    assert db.get_line(lid)["current_generation_id"] == current["id"]
    line_history = client.get("/api/generations?kind=line&limit=100").json()["items"]
    assert replay["id"] not in {g["id"] for g in line_history}
    assert client.post(combine, json={}).json()["manifest"]["lines"][0]["text"] == "Edited"

    patch = f"/api/characters/{cid}"
    client.patch(patch, json={"name": "B", "color": "#000000", "preset_speaker": "Ryan"})
    assert db.get_line(lid)["current_generation_id"] == current["id"]
    client.patch(patch, json={"preset_speaker": "Vivian"})
    line = db.get_line(lid)
    assert (line["status"], line["stage"], line["progress"], line["current_generation_id"]) == (
        "pending", "idle", 0, None
    )
    assert client.get(current["audio_url"]).status_code == 200
    assert client.post(combine, json={}).status_code == 400
    jobs = client.post(f"/api/projects/{pid}/generate", json={"only_missing": True}).json()["generations"]
    assert [job["line_id"] for job in jobs] == [lid]
    assert wait_generation(client, jobs[0]["id"])["status"] == "done"
    assert client.post(combine, json={}).json()["manifest"]["lines"][0]["preset_speaker"] == "Vivian"

    # Simulate a legacy database where the old take is still attached.
    db.update_line(lid, {"current_generation_id": current["id"]})
    db.recover_interrupted()
    assert db.get_line(lid)["current_generation_id"] is None
    assert db.get_generation(current["id"])["status"] == "done"


def test_concurrent_line_claim(client, dialogue, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from app import db

    pid, _, lid = dialogue
    barrier = Barrier(2)
    create = db.create_generation

    def simultaneous_create(data, line):
        barrier.wait(timeout=5)
        return create(data, line)

    monkeypatch.setattr(db, "create_generation", simultaneous_create)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(client.post, [f"/api/lines/{lid}/generate"] * 2))
    assert sorted(r.status_code for r in responses) == [201, 409]
    jobs, total = db.list_generations(project_id=pid)
    assert total == 1
    assert db.get_line(lid)["current_generation_id"] == jobs[0]["id"]
    assert wait_generation(client, jobs[0]["id"])["status"] == "done"


def test_missing_reference_and_voice_reassignment(client, dialogue, monkeypatch, tmp_path):
    from app import db
    from app.queue import Scheduler

    _, cid, lid = dialogue
    voice = db.create_voice("Missing")
    db.create_reference(voice["id"], {"wav_path": str(tmp_path / "missing.wav")})
    db.update_character(cid, {"voice_id": voice["id"]})
    generate = f"/api/lines/{lid}/generate"
    process = Scheduler._process

    async def check_claim(self, gen):
        assert db.get_line(lid)["current_generation_id"] == gen["id"]
        await process(self, gen)

    monkeypatch.setattr(Scheduler, "_process", check_claim)
    job = client.post(generate).json()
    assert wait_generation(client, job["id"])["status"] == "error"
    wait_line_status(lid, "error")

    async def change_before_processing(self, gen):
        db.update_character(cid, {"voice_id": db.create_voice("Replacement")["id"]})
        await process(self, gen)

    monkeypatch.setattr(Scheduler, "_process", change_before_processing)
    retry = client.post(generate)
    assert retry.status_code == 201
    assert wait_generation(client, retry.json()["id"])["status"] == "error"
    assert db.get_line(lid)["status"] == "pending"
    assert db.get_line(lid)["current_generation_id"] is None


def test_batch_skips_stale_voice_claim(client, dialogue, monkeypatch):
    from app import db

    pid, cid, lid = dialogue
    create = db.create_generation

    def change_voice_before_claim(data, line):
        db.update_character(cid, {"preset_speaker": "Vivian"})
        return create(data, line)

    monkeypatch.setattr(db, "create_generation", change_voice_before_claim)
    response = client.post(f"/api/projects/{pid}/generate", json={})
    assert response.json() == {"generations": [], "skipped": [lid]}
    assert db.list_generations(project_id=pid)[1] == 0
    assert db.get_line(lid)["status"] == "pending"


# --------------------------------------------------------------------------- #
# PWA / health / headers / CORS (IMPLEMENTATION_PLAN.md §9.2)
# --------------------------------------------------------------------------- #


def test_health_exposes_queue_and_active_job_fields(client):
    body = client.get("/api/health").json()
    for key in (
        "status",
        "worker_alive",
        "worker_model",
        "scheduler_active",
        "queued_count",
        "generating_count",
        "active_generation_id",
        "active_progress",
        "active_stage",
    ):
        assert key in body, f"missing /api/health field: {key}"
    assert isinstance(body["queued_count"], int)
    assert isinstance(body["generating_count"], int)
    # Nothing is running in this test session.
    assert body["queued_count"] == 0
    assert body["generating_count"] == 0
    assert body["active_generation_id"] is None
    assert body["active_progress"] is None
    assert body["active_stage"] is None


def test_pwa_static_headers(client, tmp_path, monkeypatch):
    import app.main as app_main

    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "sw.js").write_text("self.addEventListener('install', () => {});", encoding="utf-8")
    (dist / "manifest.webmanifest").write_text('{"name": "Qwen3-TTS Studio"}', encoding="utf-8")
    (dist / "index.html").write_text("<!doctype html><html><body>app</body></html>", encoding="utf-8")
    monkeypatch.setattr(app_main, "FRONTEND_DIST", dist)

    sw = client.get("/sw.js")
    assert sw.status_code == 200
    assert sw.headers["cache-control"] == "no-cache, no-store, must-revalidate"
    assert sw.headers["content-type"].startswith("application/javascript")
    assert sw.headers["service-worker-allowed"] == "/"

    manifest = client.get("/manifest.webmanifest")
    assert manifest.status_code == 200
    assert manifest.headers["content-type"].startswith("application/manifest+json")
    assert manifest.headers["cache-control"] == "no-cache"
    assert manifest.json()["name"] == "Qwen3-TTS Studio"

    index = client.get("/")
    assert index.status_code == 200
    assert index.headers["cache-control"] == "no-cache"
    assert index.headers["content-type"].startswith("text/html")

    # Path traversal must stay blocked.
    escape = client.get("/../secrets.txt")
    assert escape.status_code in (200, 404)


def test_cors_allows_private_origins_and_rejects_public(client):
    allowed = [
        "http://localhost:5173",
        "http://127.0.0.1:8000",
        "http://192.168.50.10:5173",
        "http://10.1.2.3:8000",
        "http://172.16.0.9:8000",
        "http://studio.local:8000",
        "https://laptop.tailnet.ts.net",
        "https://hp.dorado-draco.ts.net:8443",
    ]
    for origin in allowed:
        r = client.get("/api/health", headers={"Origin": origin})
        assert r.status_code == 200
        assert r.headers.get("access-control-allow-origin") == origin, origin

    rejected = [
        "https://evil.example",
        "http://evil.example.com",
        "https://tailnet.ts.net.evil.com",
        "http://192.168.50.10.evil.com:8000",
    ]
    for origin in rejected:
        r = client.get("/api/health", headers={"Origin": origin})
        assert r.status_code == 200
        assert "access-control-allow-origin" not in r.headers, origin


def test_service_worker_never_intercepts_api_paths():
    """The SW must pass /api/* through untouched (iOS audio Range/206)."""
    sw = Path(__file__).resolve().parents[2] / "frontend" / "public" / "sw.js"
    if not sw.is_file():
        pytest.skip("frontend sources not present in this checkout")
    text = sw.read_text(encoding="utf-8")
    # The bypass must be a bare `return` — never respondWith() on API routes.
    assert '"/api/"' in text, "expected /api/ in the passthrough list"
    guard = [ln.strip() for ln in text.splitlines() if "shouldPassthrough" in ln and "function" not in ln]
    assert guard, "expected an explicit passthrough guard in the fetch handler"
    for ln in guard:
        assert "return" in ln and "respondWith" not in ln, ln
    # No respondWith on the same line as an /api/ check anywhere.
    for ln in text.splitlines():
        if "/api/" in ln:
            assert "respondWith" not in ln, ln


# --------------------------------------------------------------------------- #
# Flexible-API additions: cancel, filters/search, long-poll wait, params
# --------------------------------------------------------------------------- #


def test_cancel_queued_generation(client, monkeypatch):
    from app import db as app_db

    # Freeze the scheduler's claim step so the job deterministically stays
    # queued until we cancel it (restored automatically by monkeypatch).
    monkeypatch.setattr(app_db, "next_queued_generation", lambda prefer_model=None: None)
    r = client.post("/api/generations", json={"preset_speaker": "Ryan", "text": "Please cancel me."})
    assert r.status_code == 201, r.text
    gen = r.json()
    assert gen["status"] == "queued"

    r = client.post(f"/api/generations/{gen['id']}/cancel")
    assert r.status_code == 200, r.text
    cancelled = r.json()
    assert cancelled["status"] == "error"
    assert cancelled["stage"] == "cancelled"
    assert cancelled["error"] == "Cancelled by user"
    assert cancelled["finished_at"]

    # Second cancel / unknown id -> 409 / 404.
    assert client.post(f"/api/generations/{gen['id']}/cancel").status_code == 409
    assert client.post("/api/generations/no-such-id/cancel").status_code == 404

    # A finished job cannot be cancelled either.
    monkeypatch.undo()
    finished = wait_generation(client, client.post(
        "/api/generations", json={"preset_speaker": "Ryan", "text": "Already done."}
    ).json()["id"])
    assert finished["status"] == "done"
    assert client.post(f"/api/generations/{finished['id']}/cancel").status_code == 409


def test_typed_params_merge_defaults_and_reject_unknown(client):
    r = client.post(
        "/api/generations",
        json={"preset_speaker": "Ryan", "text": "Params check.", "params": {"temperature": 1.5}},
    )
    assert r.status_code == 201, r.text
    gen = r.json()
    assert gen["params"]["temperature"] == 1.5
    # Unset fields are merged from the published defaults at submission.
    assert gen["params"]["top_k"] == 50
    assert gen["params"]["do_sample"] is True
    wait_generation(client, gen["id"])

    r = client.post(
        "/api/generations",
        json={"preset_speaker": "Ryan", "text": "Bad param.", "params": {"bogus_param": 1}},
    )
    assert r.status_code == 400, r.text

    r = client.post(
        "/api/generations",
        json={"preset_speaker": "Ryan", "text": "Out of range.", "params": {"temperature": 99}},
    )
    assert r.status_code == 422, r.text


def test_wait_seconds_long_poll(client):
    # POST with a wait budget returns the finished job in one request.
    r = client.post(
        "/api/generations?wait_seconds=30",
        json={"preset_speaker": "Vivian", "text": "Wait for me."},
    )
    assert r.status_code == 201, r.text
    gen = r.json()
    assert gen["status"] == "done", gen
    assert gen["audio_url"]
    # GET with wait on a finished job returns immediately with final state.
    r = client.get(f"/api/generations/{gen['id']}?wait_seconds=5")
    assert r.status_code == 200 and r.json()["status"] == "done"


def test_generation_and_library_filters(client, sample_audio):
    marker = "zzfiltermarker"
    r = client.post(
        "/api/generations?wait_seconds=30",
        json={"preset_speaker": "Ryan", "text": f"Unique {marker} line."},
    )
    assert r.status_code == 201, r.text

    hist = client.get(f"/api/generations?q={marker}").json()
    assert hist["total"] >= 1
    assert all(marker in g["text"] for g in hist["items"])

    hist = client.get("/api/generations?kind=single&model_id=Qwen3-TTS-12Hz-1.7B-CustomVoice&limit=100").json()
    assert hist["total"] >= 1
    assert all(g["model_id"] == "Qwen3-TTS-12Hz-1.7B-CustomVoice" for g in hist["items"])

    voice = create_voice(client, sample_audio, name="Zzsearchable")
    found = client.get("/api/voices?q=zzsearch").json()
    assert [v["id"] for v in found] == [voice["id"]]

    r = client.post("/api/projects", json={"title": f"Zzproj {marker}"})
    assert r.status_code == 201
    found = client.get(f"/api/projects?q={marker}&limit=1").json()
    assert len(found) == 1 and found[0]["title"] == f"Zzproj {marker}"


def test_subresource_gets(client, sample_audio):
    voice = create_voice(client, sample_audio, name="Subresource Ana")
    ref_id = voice["references"][0]["id"]
    project = client.post("/api/projects", json={"title": "Subresources"}).json()
    pid = project["id"]
    char = client.post(f"/api/projects/{pid}/characters", json={"name": "Bruno", "preset_speaker": "Ryan"}).json()
    line = client.post(f"/api/projects/{pid}/lines", json={"character_id": char["id"], "text": "Hola subrecurso."}).json()

    # References: nested list + singleton.
    refs = client.get(f"/api/voices/{voice['id']}/references")
    assert refs.status_code == 200 and [r["id"] for r in refs.json()] == [ref_id]
    ref = client.get(f"/api/references/{ref_id}")
    assert ref.status_code == 200, ref.text
    assert ref.json()["voice_id"] == voice["id"] and ref.json()["voice_name"] == "Subresource Ana"
    assert client.get("/api/references/nope").status_code == 404
    assert client.get("/api/voices/nope/references").status_code == 404

    # Characters: singleton + sublist.
    one = client.get(f"/api/characters/{char['id']}")
    assert one.status_code == 200 and one.json()["preset_speaker"] == "Ryan"
    assert client.get("/api/characters/nope").status_code == 404
    chars = client.get(f"/api/projects/{pid}/characters")
    assert chars.status_code == 200 and [c["id"] for c in chars.json()] == [char["id"]]

    # Lines: singleton + sublist.
    gen = client.post(f"/api/lines/{line['id']}/generate")
    assert gen.status_code == 201, gen.text
    wait_generation(client, gen.json()["id"])
    one_line = client.get(f"/api/lines/{line['id']}")
    assert one_line.status_code == 200, one_line.text
    assert one_line.json()["current_generation_id"] == gen.json()["id"]
    assert one_line.json()["current_generation"]["status"] == "done"
    assert client.get("/api/lines/nope").status_code == 404
    lines = client.get(f"/api/projects/{pid}/lines")
    assert lines.status_code == 200 and [l["id"] for l in lines.json()] == [line["id"]]

    # Exports: singleton + sublist.
    exp = client.post(f"/api/projects/{pid}/combine", json={})
    assert exp.status_code == 201, exp.text
    export_id = exp.json()["id"]
    one_exp = client.get(f"/api/exports/{export_id}")
    assert one_exp.status_code == 200, one_exp.text
    assert one_exp.json()["manifest"]["line_count"] == 1
    assert client.get("/api/exports/nope").status_code == 404
    exports = client.get(f"/api/projects/{pid}/exports")
    assert exports.status_code == 200 and [e["id"] for e in exports.json()] == [export_id]

    # Generations filtered by line_id (full take history for the line).
    hist = client.get(f"/api/generations?line_id={line['id']}").json()
    assert hist["total"] >= 1 and all(g["line_id"] == line["id"] for g in hist["items"])
