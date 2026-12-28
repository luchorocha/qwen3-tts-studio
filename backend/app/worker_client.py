"""Async client/supervisor for the isolated inference worker subprocess."""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Callable

from .config import BACKEND_DIR, DATA_DIR, DEVICE, MODELS_DIR, THREADS

ProgressCb = Callable[[dict[str, Any]], None]
StatusCb = Callable[[dict[str, Any]], None]


class WorkerError(RuntimeError):
    pass


class WorkerClient:
    def __init__(
        self,
        on_status: StatusCb | None = None,
        *,
        command: list[str] | None = None,
        ready_timeout: float = 30.0,
    ):
        self.proc: asyncio.subprocess.Process | None = None
        self.reader_task: asyncio.Task | None = None
        self.pending: dict[str, asyncio.Future] = {}
        self.progress_cbs: dict[str, ProgressCb] = {}
        self.activity: dict[str, float] = {}
        self.next_id = 0
        self.alive = False
        self.ready_event = asyncio.Event()
        self.status: dict[str, Any] = {}
        self.on_status = on_status
        self._log_file = None
        self._start_lock = asyncio.Lock()
        self.fatal_error: str | None = None
        self.command = command
        self.ready_timeout = ready_timeout

    @property
    def loaded_model(self) -> str | None:
        return self.status.get("loaded_model")

    async def start(self) -> None:
        async with self._start_lock:
            if self.alive and self.proc and self.proc.returncode is None:
                return
            if self.proc is not None or self.reader_task is not None:
                await self._teardown(self.proc, self.reader_task)
            log_path = DATA_DIR / "logs" / "worker.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            self._close_log()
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
            self.status = {}
            self.alive = False
            cmd = self.command or [sys.executable, "-m", "worker.main"]
            try:
                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    cwd=str(BACKEND_DIR),
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=self._log_file,
                    env=env,
                )
            except Exception:
                self._close_log()
                raise
            self.proc = proc
            self.alive = True
            reader = asyncio.create_task(self._read_loop(proc), name="worker-reader")
            self.reader_task = reader
            try:
                await asyncio.wait_for(self.ready_event.wait(), timeout=self.ready_timeout)
                if self.fatal_error:
                    raise WorkerError(self.fatal_error)
                if not self.alive or self.proc is not proc:
                    raise WorkerError(
                        "Inference worker exited before becoming ready "
                        "(see data/logs/worker.log)"
                    )
            except asyncio.TimeoutError as exc:
                await self._teardown(proc, reader)
                self._close_log()
                raise WorkerError("Inference worker did not become ready in time") from exc
            except BaseException:
                await self._teardown(proc, reader)
                self._close_log()
                raise

    def _close_log(self) -> None:
        if self._log_file:
            try:
                self._log_file.close()
            finally:
                self._log_file = None

    async def _teardown(
        self,
        proc: asyncio.subprocess.Process | None,
        reader: asyncio.Task | None,
    ) -> None:
        """Stop a worker process and its reader without leaking either."""
        if proc is not None and proc.returncode is None:
            try:
                proc.terminate()
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(proc.wait(), timeout=5)
            except asyncio.TimeoutError:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                try:
                    await asyncio.wait_for(proc.wait(), timeout=5)
                except (asyncio.TimeoutError, ProcessLookupError):
                    pass
        if reader is not None and not reader.done():
            reader.cancel()
            try:
                await reader
            except (asyncio.CancelledError, Exception):
                pass
        if proc is not None and self.proc is proc:
            self.alive = False
            self.proc = None
            self.reader_task = None

    def _settle(self, proc: asyncio.subprocess.Process) -> None:
        """Clean up state after the current worker's stdout reaches EOF."""
        if self.proc is not proc:
            return
        self.alive = False
        self.proc = None
        self.reader_task = None
        self.ready_event.set()
        self.status = {**self.status, "loaded_model": None, "alive": False}
        err = WorkerError("Inference worker exited unexpectedly (see data/logs/worker.log)")
        for _, fut in list(self.pending.items()):
            if not fut.done():
                fut.set_exception(err)
        self.pending.clear()
        self.progress_cbs.clear()
        self.activity.clear()
        if self.on_status:
            self.on_status(self.status)

    def _sync_worker_status(self, data: dict) -> None:
        self.status["loaded_model"] = data.get("model_id")
        for key in ("backend", "device", "dtype", "peak_rss_mb", "rss_mb", "torch_version"):
            if data.get(key) is not None:
                self.status[key] = data[key]

    async def _read_loop(self, proc: asyncio.subprocess.Process) -> None:
        assert proc.stdout
        try:
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                if self.proc is not proc:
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
                    req_id = msg.get("id") or ""
                    if req_id in self.pending:
                        self.activity[req_id] = time.monotonic()
                    cb = self.progress_cbs.get(req_id)
                    if cb:
                        try:
                            cb(msg)
                        except Exception:
                            pass
                elif mtype == "result":
                    req_id = msg.get("id") or ""
                    self.progress_cbs.pop(req_id, None)
                    self.activity.pop(req_id, None)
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
            self._settle(proc)

    def _discard_request(self, req_id: str) -> None:
        self.pending.pop(req_id, None)
        self.progress_cbs.pop(req_id, None)
        self.activity.pop(req_id, None)

    async def _wait_with_activity(
        self,
        cmd: str,
        req_id: str,
        fut: asyncio.Future,
        inactivity_timeout: float,
    ) -> Any:
        since = time.monotonic()
        while True:
            last = self.activity.get(req_id, since)
            remaining = inactivity_timeout - (time.monotonic() - last)
            if remaining <= 0:
                self._discard_request(req_id)
                raise WorkerError(
                    f"Worker command {cmd} stalled: no progress for {inactivity_timeout:g}s"
                )
            try:
                return await asyncio.wait_for(asyncio.shield(fut), timeout=min(remaining, 1.0))
            except asyncio.TimeoutError:
                continue
            except asyncio.CancelledError:
                self._discard_request(req_id)
                raise

    async def request(
        self,
        cmd: str,
        payload: dict | None = None,
        progress_cb: ProgressCb | None = None,
        timeout: float | None = None,
        inactivity_timeout: float | None = None,
    ) -> Any:
        if not self.alive:
            await self.start()
        proc = self.proc
        if proc is None or proc.stdin is None:
            raise WorkerError("Inference worker is not running")
        self.next_id += 1
        req_id = str(self.next_id)
        loop = asyncio.get_running_loop()
        fut: asyncio.Future = loop.create_future()
        self.pending[req_id] = fut
        self.activity[req_id] = time.monotonic()
        if progress_cb:
            self.progress_cbs[req_id] = progress_cb
        msg = {"id": req_id, "cmd": cmd, "payload": payload or {}}
        try:
            proc.stdin.write((json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8"))
            await proc.stdin.drain()
        except Exception as exc:
            self._discard_request(req_id)
            raise WorkerError(f"Could not send command to worker: {exc}") from exc
        if timeout is not None:
            try:
                return await asyncio.wait_for(fut, timeout=timeout)
            except asyncio.TimeoutError:
                self._discard_request(req_id)
                raise WorkerError(f"Worker command {cmd} timed out after {timeout}s")
        if inactivity_timeout is not None:
            return await self._wait_with_activity(cmd, req_id, fut, inactivity_timeout)
        return await fut

    async def stop(self) -> None:
        if self.alive:
            try:
                await self.request("shutdown", timeout=3)
            except Exception:
                pass
        await self._teardown(self.proc, self.reader_task)
        self.alive = False
        self.proc = None
        self.reader_task = None
        self._close_log()
