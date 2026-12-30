"""FastAPI application entrypoint for Qwen3-TTS Studio."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import api_docs, db, runtime
from .config import DATA_DIR, FRONTEND_DIST, ensure_dirs
from .queue import Scheduler
from .routes import generations, projects, system, transcription, voices
from .worker_client import WorkerClient

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("qwen3-tts-studio")


@asynccontextmanager
async def lifespan(app: FastAPI):
    ensure_dirs()
    db.init_db()
    interrupted = db.recover_interrupted()
    if interrupted:
        logger.warning("Marked %d interrupted generation(s) as error after restart", len(interrupted))
    worker = WorkerClient()
    runtime.worker = worker
    runtime.started_at = db.now_iso()
    scheduler = Scheduler(worker)
    runtime.scheduler = scheduler
    await worker.start()
    scheduler.start()
    logger.info("Qwen3-TTS Studio started (data dir: %s)", DATA_DIR)
    try:
        yield
    finally:
        await scheduler.stop()
        await worker.stop()
        runtime.worker = None
        runtime.scheduler = None


def create_app() -> FastAPI:
    app = FastAPI(
        title="Qwen3-TTS Studio", version="1.1.0", lifespan=lifespan,
        description=api_docs.DESCRIPTION, openapi_tags=api_docs.TAGS,
        servers=[{"url": "http://127.0.0.1:8000", "description": "Default local origin (use your own host/port when bound elsewhere)"}],
        swagger_ui_parameters={"validatorUrl": None},
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173", "http://localhost:8000", "http://127.0.0.1:8000"],
        # Dev servers on LAN addresses (./start.sh --lan, Vite --host) plus
        # Tailscale MagicDNS names.  Arbitrary public origins stay rejected.
        allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1|10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|172\.(1[6-9]|2\d|3[0-1])\.\d+\.\d+|[\w.-]+\.(local|ts\.net))(:\d+)?$",
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(system.router)
    app.include_router(voices.router)
    app.include_router(generations.router)
    app.include_router(projects.router)
    app.include_router(transcription.router)

    assets_dir = FRONTEND_DIST / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(404, "Not found")
        if FRONTEND_DIST.is_dir():
            candidate = (FRONTEND_DIST / full_path).resolve()
            try:
                candidate.relative_to(FRONTEND_DIST.resolve())
                if full_path and candidate.is_file():
                    name = candidate.name
                    if name == "sw.js":
                        # Service workers must never be cached, otherwise
                        # rebuilds keep serving the old app shell.
                        return FileResponse(
                            str(candidate),
                            media_type="application/javascript",
                            headers={
                                "Cache-Control": "no-cache, no-store, must-revalidate",
                                "Service-Worker-Allowed": "/",
                            },
                        )
                    if name == "manifest.webmanifest":
                        return FileResponse(
                            str(candidate),
                            media_type="application/manifest+json",
                            headers={"Cache-Control": "no-cache"},
                        )
                    if name == "index.html":
                        return FileResponse(
                            str(candidate),
                            headers={"Cache-Control": "no-cache"},
                        )
                    return FileResponse(str(candidate))
            except Exception:
                pass
            index = FRONTEND_DIST / "index.html"
            if index.is_file():
                return FileResponse(str(index), headers={"Cache-Control": "no-cache"})
        return JSONResponse(
            status_code=200,
            content={
                "message": "Qwen3-TTS Studio API is running, but the frontend is not built yet.",
                "hint": "Run ./scripts/install.sh (or cd frontend && npm ci && npm run build) to build the UI.",
                "docs": "/docs",
            },
        )

    return app


app = create_app()
