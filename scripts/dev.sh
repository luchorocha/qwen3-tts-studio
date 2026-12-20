#!/usr/bin/env bash
# Development mode: FastAPI backend with auto-reload on :8000 and Vite dev
# server (HMR) on :5173 (proxies /api to :8000).
#
# Usage:
#   ./scripts/dev.sh          # loopback only (default)
#   ./scripts/dev.sh --lan    # reachable from phones on your LAN + QR code
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

WANT_LAN=0
while [ $# -gt 0 ]; do
  case "$1" in
    --lan) WANT_LAN=1 ;;
    -h|--help)
      sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *)
      echo "ERROR: unknown option: $1 (try --help)" >&2
      exit 2
      ;;
  esac
  shift
done

if [ ! -x "$ROOT/.venv/bin/python" ]; then
  echo "ERROR: .venv not found. Run ./scripts/install.sh first." >&2
  exit 1
fi
if [ ! -d "$ROOT/frontend/node_modules" ]; then
  echo "ERROR: frontend/node_modules missing. Run ./scripts/install.sh first." >&2
  exit 1
fi

if [ -n "${HOST:-}" ]; then
  :
elif [ "$WANT_LAN" -eq 1 ]; then
  HOST="0.0.0.0"
else
  HOST="127.0.0.1"
fi
export HOST
export PORT="${PORT:-8000}"
export QWEN_TTS_DEVICE="${QWEN_TTS_DEVICE:-cpu}"
export HF_HUB_OFFLINE=1
export TRANSFORMERS_OFFLINE=1
export HF_DATASETS_OFFLINE=1
export TOKENIZERS_PARALLELISM=false
if [ -z "${QWEN_TTS_THREADS:-}" ]; then
  export QWEN_TTS_THREADS="$(nproc 2>/dev/null || echo 8)"
fi

# Vite host: expose the HMR server too when --lan is set (phones then load
# the UI from :5173 while /api proxies to :8000).
VITE_HOST="127.0.0.1"
[ "$WANT_LAN" -eq 1 ] && VITE_HOST="0.0.0.0"

echo "==> Starting backend (reload) on http://${HOST}:${PORT}"
mkdir -p "$ROOT/data/logs"
"$ROOT/.venv/bin/python" -m uvicorn app.main:app \
  --app-dir "$ROOT/backend" --host "$HOST" --port "$PORT" --workers 1 --reload \
  > "$ROOT/data/logs/dev-backend.log" 2>&1 &
BACK_PID=$!

echo "==> Starting Vite dev server on http://localhost:5173"
(
  cd "$ROOT/frontend"
  exec npm run dev -- --host "$VITE_HOST" --port 5173
) &
FRONT_PID=$!

cleanup() {
  echo
  echo "==> Stopping dev servers"
  kill "$FRONT_PID" 2>/dev/null || true
  kill "$BACK_PID" 2>/dev/null || true
  wait 2>/dev/null || true
}
trap cleanup EXIT INT TERM

echo "    UI:  http://localhost:5173"
echo "    API: http://localhost:${PORT}/docs  (backend log: data/logs/dev-backend.log)"
if [ "$WANT_LAN" -eq 1 ]; then
  if [ -x "$ROOT/.venv/bin/python" ]; then
    "$ROOT/.venv/bin/python" "$ROOT/scripts/show_qr.py" --port 5173 --scheme http || true
  fi
fi
echo "    Press Ctrl+C to stop both."
wait -n "$BACK_PID" "$FRONT_PID" || true
