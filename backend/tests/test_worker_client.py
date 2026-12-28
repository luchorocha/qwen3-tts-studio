"""WorkerClient supervision, cleanup and stalled-request regression tests."""
from __future__ import annotations

import asyncio
import os
import sys
import time

import pytest

from app import db, queue
from app.queue import Scheduler
from app.worker_client import WorkerClient, WorkerError

FAKE_WORKER = """
import json
import sys
import time


def send(obj):
    sys.stdout.write(json.dumps(obj) + "\\n")
    sys.stdout.flush()


send({"type": "ready", "data": {"loaded_model": None, "alive": True}})
for raw in sys.stdin:
    raw = raw.strip()
    if not raw:
        continue
    msg = json.loads(raw)
    cmd = msg.get("cmd")
    rid = msg.get("id")
    if cmd == "ping":
        send({"type": "result", "id": rid, "ok": True, "data": {"pong": True}})
    elif cmd == "trickle":
        for i in range(4):
            time.sleep(0.1)
            send({"type": "progress", "id": rid, "stage": "generating", "progress": 0.2 * (i + 1)})
        send({"type": "result", "id": rid, "ok": True, "data": {"done": True}})
    elif cmd == "silent":
        time.sleep(0.8)
        send({"type": "result", "id": rid, "ok": True, "data": {"late": True}})
    elif cmd == "generate_custom":
        time.sleep(0.8)
        send({"type": "result", "id": rid, "ok": True, "data": {"audio_path": "x.wav"}})
    elif cmd == "shutdown":
        send({"type": "result", "id": rid, "ok": True, "data": {"bye": True}})
        break
"""


@pytest.fixture
def fake_worker(tmp_path):
    script = tmp_path / "fake_worker.py"
    script.write_text(FAKE_WORKER, encoding="utf-8")
    return [sys.executable, str(script)]


def test_request_inactivity_timeout_recovers(fake_worker):
    async def scenario():
        client = WorkerClient(command=fake_worker, ready_timeout=5)
        await client.start()
        try:
            with pytest.raises(WorkerError, match="no progress"):
                await client.request("silent", inactivity_timeout=0.2)

            # Late result from the timed-out request is ignored and the client
            # stays usable for subsequent commands.
            pong = await client.request("ping", timeout=5)
            assert pong == {"pong": True}

            # Progress messages reset the inactivity clock; total runtime is
            # longer than the timeout but each gap is shorter.
            trickled = await client.request("trickle", timeout=5, inactivity_timeout=0.35)
            assert trickled == {"done": True}
            assert client.pending == {}
        finally:
            await client.stop()

    asyncio.run(scenario())


def test_start_timeout_terminates_process_and_resets_state(tmp_path):
    pid_file = tmp_path / "worker.pid"
    script = tmp_path / "never_ready.py"
    script.write_text(
        f"import os, time\n"
        f"open({str(pid_file)!r}, 'w').write(str(os.getpid()))\n"
        f"time.sleep(60)\n",
        encoding="utf-8",
    )

    async def scenario():
        client = WorkerClient(command=[sys.executable, str(script)], ready_timeout=1.0)
        with pytest.raises(WorkerError, match="did not become ready"):
            await client.start()
        assert client.alive is False
        assert client.proc is None
        assert client.reader_task is None

        pid = int(pid_file.read_text())
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)

        # A failed start must not make the client look alive; the next call
        # spawns a fresh worker and times out again instead of returning.
        started = time.monotonic()
        with pytest.raises(WorkerError, match="did not become ready"):
            await client.start()
        assert time.monotonic() - started >= 0.5
        assert client.alive is False
        await client.stop()

    asyncio.run(scenario())


def test_stalled_worker_request_marks_generation_error(tmp_path, monkeypatch, fake_worker):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "stalled.db")
    db.init_db()
    monkeypatch.setattr(queue, "GENERATION_INACTIVITY_TIMEOUT", 0.2)
    # Keep the app's background scheduler from picking up the test row.
    monkeypatch.setattr(db, "next_queued_generation", lambda prefer_model=None: None)

    gen = db.create_generation({
        "text": "Hola",
        "model_id": "Qwen3-TTS-12Hz-1.7B-CustomVoice",
        "preset_speaker": "Ryan",
        "params": {},
    })

    async def scenario():
        worker = WorkerClient(command=fake_worker, ready_timeout=5)
        await worker.start()
        scheduler = Scheduler(worker)
        try:
            started = time.monotonic()
            await scheduler._process(db.get_generation(gen["id"]))
            return time.monotonic() - started
        finally:
            await worker.stop()

    elapsed = asyncio.run(scenario())
    assert elapsed < 2.0
    failed = db.get_generation(gen["id"])
    assert failed["status"] == "error"
    assert "no progress" in (failed["error"] or "").lower()
