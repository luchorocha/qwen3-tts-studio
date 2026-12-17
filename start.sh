#!/usr/bin/env bash
# Production-style launcher: builds nothing, serves the built UI + API at
# http://localhost:8000 (override with PORT / HOST).
#
# Runtime is fully offline: local model directories + HF offline flags.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

if [ ! -x "$ROOT/.venv/bin/python" ]; then
  echo "ERROR: .venv not found. Run ./scripts/install.sh first." >&2
  exit 1
fi
if [ ! -f "$ROOT/frontend/dist/index.html" ]; then
  echo "ERROR: frontend/dist not built. Run ./scripts/install.sh (or: cd frontend && npm ci && npm run build)." >&2
  exit 1
fi
if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "WARNING: ffmpeg not found on PATH. Uploading reference audio will fail until FFmpeg is installed." >&2
fi

export HOST="${HOST:-127.0.0.1}"
export PORT="${PORT:-8000}"
export QWEN_TTS_DEVICE="${QWEN_TTS_DEVICE:-cpu}"
# Offline runtime: models are loaded from QWEN_TTS_MODELS_DIR, never the Hub.
export HF_HUB_OFFLINE=1
export TRANSFORMERS_OFFLINE=1
export HF_DATASETS_OFFLINE=1
export TOKENIZERS_PARALLELISM=false
# One thread per logical CPU by default; override e.g. QWEN_TTS_THREADS=8 ./start.sh
if [ -z "${QWEN_TTS_THREADS:-}" ]; then
  export QWEN_TTS_THREADS="$(nproc 2>/dev/null || echo 8)"
fi

echo "==> Qwen3-TTS Studio"
echo "    URL:    http://localhost:${PORT}  (listening on ${HOST}:${PORT})"
echo "    Data:   ${QWEN_TTS_DATA_DIR:-$ROOT/data}"
echo "    Models: ${QWEN_TTS_MODELS_DIR:-$HOME/.local/share/qwen3-tts/models}"
echo "    Threads: ${QWEN_TTS_THREADS} | Device: ${QWEN_TTS_DEVICE} | Offline mode: on"
echo "    Press Ctrl+C to stop."

exec "$ROOT/.venv/bin/python" -m uvicorn app.main:app \
  --app-dir "$ROOT/backend" \
  --host "$HOST" \
  --port "$PORT" \
  --workers 1
