"""Persistent single-worker generation queue/scheduler."""
from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path

from . import db
from .config import DATA_DIR
from .worker_client import WorkerClient, WorkerError

logger = logging.getLogger("qwen3-tts-studio.queue")

# Abort a generation when the worker emits no progress for this long. Long
# generations are fine as long as the engine keeps reporting token progress;
# this only catches a hung worker that would otherwise stall the queue forever.
GENERATION_INACTIVITY_TIMEOUT = float(os.environ.get("QWEN_TTS_GENERATION_TIMEOUT", "900"))


class Scheduler:
    """Pulls queued generations from SQLite and feeds them one at a time to the worker."""

    def __init__(self, worker: WorkerClient):
        self.worker = worker
        self.event = asyncio.Event()
        self.task: asyncio.Task | None = None
        self.current_generation_id: str | None = None

    def notify(self) -> None:
        self.event.set()

    def start(self) -> None:
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self._run(), name="generation-scheduler")

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except (asyncio.CancelledError, Exception):
                pass
            self.task = None

    async def _run(self) -> None:
        while True:
            try:
                if not self.worker.alive:
                    try:
                        await self.worker.start()
                    except Exception as exc:
                        logger.warning("Worker start failed: %s", exc)
                        await asyncio.sleep(1.0)
                        continue
                gen = db.next_queued_generation(prefer_model=self.worker.loaded_model)
                if not gen:
                    self.event.clear()
                    try:
                        await asyncio.wait_for(self.event.wait(), timeout=1.0)
                    except asyncio.TimeoutError:
                        pass
                    continue
                await self._process(gen)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # pragma: no cover - defensive loop guard
                logger.exception("Scheduler loop error: %s", exc)
                await asyncio.sleep(1.0)

    def _make_progress_cb(self, gen_id: str, line_id: str | None):
        def cb(msg: dict) -> None:
            try:
                stage = msg.get("stage", "generating")
                progress = float(msg.get("progress", 0.0))
                fields: dict = {"stage": stage, "progress": progress}
                if msg.get("tokens") is not None:
                    fields["tokens"] = int(msg["tokens"])
                db.update_generation(gen_id, fields)
                if line_id:
                    with db.connect() as conn:
                        conn.execute(
                            "UPDATE lines SET progress=?, stage=? WHERE id=? AND current_generation_id=?",
                            (progress, stage, line_id, gen_id),
                        )
            except Exception:
                logger.exception("Failed to persist progress")
        return cb

    async def _process(self, gen: dict) -> None:
        gen_id = gen["id"]
        line_id = gen.get("line_id")
        self.current_generation_id = gen_id
        try:
            # Atomic claim: only proceed if the job is still queued (a queued
            # job may have been cancelled between selection and processing).
            with db.connect() as conn:
                claim = conn.execute(
                    "UPDATE generations SET status='generating', stage='starting', progress=0.01, "
                    "started_at=? WHERE id=? AND status='queued'",
                    (db.now_iso(), gen_id),
                )
            if not claim.rowcount:
                logger.info("Generation %s was cancelled before processing; skipping", gen_id)
                return
            if line_id:
                with db.connect() as conn:
                    conn.execute(
                        "UPDATE lines SET status='generating', stage='starting', progress=0.01 WHERE id=? AND current_generation_id=?",
                        (line_id, gen_id),
                    )
            params = json.loads(gen.get("params_json") or "{}")
            out_abs = (DATA_DIR / "audio" / f"{gen_id}.wav").resolve()
            out_abs.parent.mkdir(parents=True, exist_ok=True)
            if gen.get("preset_speaker"):
                cmd = "generate_custom"
                payload = {
                    "model_id": gen["model_id"],
                    "preset_speaker": gen["preset_speaker"],
                    "text": gen["text"],
                    "language": gen["language"],
                    "instruction": gen.get("effective_instruction") or "",
                    "params": params,
                    "seed": gen.get("seed"),
                    "output_path": str(out_abs),
                }
            else:
                ref = db.get_reference(gen["reference_id"]) if gen.get("reference_id") else None
                if not ref:
                    raise RuntimeError("This generation has no voice reference (it may have been deleted).")
                ref_path = Path(ref["wav_path"])
                if not ref_path.is_file():
                    raise RuntimeError(f"Reference audio file is missing on disk: {ref_path.name}")
                cmd = "generate_clone"
                payload = {
                    "model_id": gen["model_id"],
                    "ref_path": str(ref_path),
                    "ref_text": ref.get("transcript") or "",
                    "x_vector_only": bool(ref.get("x_vector_only")),
                    "text": gen["text"],
                    "language": gen["language"],
                    # Used by engines with a style channel (VoxCPM2 `(style)` prefix).
                    "emotion": gen.get("emotion") or "",
                    "delivery": gen.get("delivery") or "",
                    "params": params,
                    "seed": gen.get("seed"),
                    "output_path": str(out_abs),
                }
            data = await self.worker.request(
                cmd,
                payload,
                progress_cb=self._make_progress_cb(gen_id, line_id),
                inactivity_timeout=GENERATION_INACTIVITY_TIMEOUT,
            )
            done_fields = {
                "status": "done",
                "progress": 1.0,
                "stage": "done",
                "error": None,
                "audio_path": f"audio/{gen_id}.wav",
                "duration_sec": data.get("duration_sec"),
                "load_ms": data.get("load_ms"),
                "prompt_ms": data.get("prompt_ms"),
                "talker_ms": data.get("talker_ms"),
                "decode_ms": data.get("decode_ms"),
                "total_ms": data.get("total_ms"),
                "rtf": data.get("rtf"),
                "tokens": data.get("tokens"),
                "peak_rss_mb": data.get("peak_rss_mb"),
                "device": data.get("device", gen.get("device")),
                "finished_at": db.now_iso(),
            }
            db.update_generation(gen_id, done_fields)
            if line_id:
                with db.connect() as conn:
                    conn.execute(
                        "UPDATE lines SET status='done', progress=1, stage='done' WHERE id=? AND current_generation_id=?",
                        (line_id, gen_id),
                    )
                    conn.execute("UPDATE projects SET updated_at=? WHERE id=?", (db.now_iso(), gen["project_id"])) if gen.get("project_id") else None
        except Exception as exc:
            message = str(exc) or exc.__class__.__name__
            logger.warning("Generation %s failed: %s", gen_id, message)
            db.update_generation(
                gen_id,
                status="error",
                stage="error",
                error=message[:1000],
                finished_at=db.now_iso(),
            )
            if line_id:
                with db.connect() as conn:
                    conn.execute(
                        "UPDATE lines SET status='error', progress=0, stage='error' WHERE id=? AND current_generation_id=?",
                        (line_id, gen_id),
                    )
        finally:
            self.current_generation_id = None
            self.event.set()
