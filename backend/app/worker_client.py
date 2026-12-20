"""Async client/supervisor for the isolated inference worker subprocess."""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any, Callable

from .config import BACKEND_DIR, DATA_DIR, DEVICE, MODELS_DIR, THREADS

ProgressCb = Callable[[dict[str, Any]], None]
StatusCb = Callable[[dict[str, Any]], None]


class WorkerError(RuntimeError):
    pass


class WorkerClient:
    def __init__(self, on_status: StatusCb | None = None):
        self.proc: asyncio.subprocess.Process | None = None
        self.reader_task: asyncio.Task | None = None
        self.pending: dict[str, asyncio.Future] = {}
        self.progress_cbs: dict[str, ProgressCb] = {}
        self.next_id = 0
        self.alive = False
        self.ready_event = asyncio.Event()
        self.status: dict[str, Any] = {}
        self.on_status = on_status
        self._log_file = None
        self._start_lock = asyncio.Lock()
        self.fatal_error: str | None = None

    @property
    def loaded_model(self) -> str | None:
        return self.status.get("loaded_model")

    async def start(self) -> None:
        async with self._start_lock:
            if self.alive and self.proc and self.proc.returncode is None:
                return
            log_path = DATA_DIR / "logs" / "worker.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            self._log_file = open(log_path, "ab")
            env = os.environ.copy()
            env.update({
                "QWEN_TTS_MODELS_DIR": str(MODELS_DIR),
                "QWEN_TTS_THREADS": str(THREADS),
                "QWEN_TTS_DEVICE": DEVICE,
                "QWEN_TTS_DATA_DIR": str(DATA_DIR),
                "PYTHONUNBUFFERED": "1",
                "HF_HUB_OFFLINE": "1",
                "TRANSFORMERS_OFFLINE": "1",
                "HF_DATASETS_OFFLINE": "1",
                "TOKENIZERS_PARALLELISM": "false",
                "OMP_NUM_THREADS": str(THREADS),
                "MKL_NUM_THREADS": str(THREADS),
                "OPENBLAS_NUM_THREADS": str(THREADS),
            })
            self.ready_event.clear()
            self.fatal_error = None
            self.proc = await asyncio.create_subprocess_exec(
                sys.executable, "-m", "worker.main",
                cwd=str(BACKEND_DIR),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=self._log_file,
                env=env,
            )
            self.alive = True
            self.reader_task = asyncio.create_task(self._read_loop())
            try:
                await asyncio.wait_for(self.ready_event.wait(), timeout=30)
            except asyncio.TimeoutError as exc:
                raise WorkerError("Inference worker did not become ready in time") from exc
            if self.fatal_error:
                raise WorkerError(self.fatal_error)

    def _sync_worker_status(self, data: dict) -> None:
        self.status["loaded_model"] = data.get("model_id")
        for key in ("backend", "device", "dtype", "peak_rss_mb", "rss_mb", "torch_version"):
            if data.get(key) is not None:
                self.status[key] = data[key]

    async def _read_loop(self) -> None:
        assert self.proc and self.proc.stdout
        try:
            while True:
                line = await self.proc.stdout.readline()
                if not line:
                    break
                try:
                    msg = json.loads(line.decode("utf-8", errors="replace"))
                except Exception:
                    continue
                mtype = msg.get("type")
                if mtype == "ready":
                    self.status = msg.get("data") or {}
                    self.ready_event.set()
                    if self.on_status:
                        self.on_status(self.status)
                elif mtype == "progress":
                    req_id = msg.get("id")
                    cb = self.progress_cbs.get(req_id or "")
                    if cb:
                        try:
                            cb(msg)
                        except Exception:
                            pass
                elif mtype == "result":
                    req_id = msg.get("id") or ""
                    cb = self.progress_cbs.pop(req_id, None)
                    fut = self.pending.pop(req_id, None)
                    if fut is None or fut.done():
                        continue
                    if msg.get("ok"):
                        data = msg.get("data") or {}
                        if isinstance(data, dict):
                            if "loaded_model" in data:
                                self.status.update(data)
                            elif "model_id" in data and "already_loaded" in data:
                                self._sync_worker_status(data)
                            elif data.get("audio_path") and data.get("model_id"):
                                self._sync_worker_status(data)
                        fut.set_result(data)
                    else:
                        fut.set_exception(WorkerError(msg.get("error") or "Worker command failed"))
                elif mtype == "fatal":
                    self.fatal_error = msg.get("error") or "Worker fatal error"
                    self.ready_event.set()
        finally:
            self.alive = False
            self.status = {**self.status, "loaded_model": None, "alive": False}
            err = WorkerError("Inference worker exited unexpectedly (see data/logs/worker.log)")
            for req_id, fut in list(self.pending.items()):
                if not fut.done():
                    fut.set_exception(err)
            self.pending.clear()
            self.progress_cbs.clear()
            if self.on_status:
                self.on_status(self.status)

    async def request(self, cmd: str, payload: dict | None = None, progress_cb: ProgressCb | None = None, timeout: float | None = None) -> Any:
        if not self.alive:
            await self.start()
        assert self.proc and self.proc.stdin
        self.next_id += 1
        req_id = str(self.next_id)
        loop = asyncio.get_running_loop()
        fut: asyncio.Future = loop.create_future()
        self.pending[req_id] = fut
        if progress_cb:
            self.progress_cbs[req_id] = progress_cb
        msg = {"id": req_id, "cmd": cmd, "payload": payload or {}}
        try:
            self.proc.stdin.write((json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8"))
            await self.proc.stdin.drain()
        except Exception as exc:
            self.pending.pop(req_id, None)
            self.progress_cbs.pop(req_id, None)
            raise WorkerError(f"Could not send command to worker: {exc}") from exc
        if timeout is not None:
            try:
                return await asyncio.wait_for(fut, timeout=timeout)
            except asyncio.TimeoutError:
                self.pending.pop(req_id, None)
                self.progress_cbs.pop(req_id, None)
                raise WorkerError(f"Worker command {cmd} timed out after {timeout}s")
        return await fut

    async def stop(self) -> None:
        if self.alive:
            try:
                await self.request("shutdown", timeout=3)
            except Exception:
                pass
        if self.proc and self.proc.returncode is None:
            try:
                self.proc.terminate()
                await asyncio.wait_for(self.proc.wait(), timeout=5)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
        self.alive = False
        if self._log_file:
            try:
                self._log_file.close()
            except Exception:
                pass
