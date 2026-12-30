#!/usr/bin/env bash
# One-time (re-runnable) installer for Qwen3-TTS Studio.
#
# - Creates an isolated project-local .venv (Python 3.12) and installs pinned deps
# - Installs the optional VoxCPM2 engine package (skip with --no-voxcpm)
# - Installs the frontend dependencies with npm and builds the static UI
# - Downloads the default Qwen3-TTS Base model (unless --skip-models)
# - Never modifies system Python, system packages, or GPU drivers.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

SKIP_MODELS=0
ALL_MODELS=0
NO_VOXCPM=0
NO_STT=0
for arg in "$@"; do
  case "$arg" in
    --skip-models) SKIP_MODELS=1 ;;
    --all-models) ALL_MODELS=1 ;;
    --voxcpm) NO_VOXCPM=0 ;;
    --no-voxcpm) NO_VOXCPM=1 ;;
    --stt) NO_STT=0 ;;
    --no-stt) NO_STT=1 ;;
    -h|--help)
      echo "Usage: scripts/install.sh [--skip-models] [--all-models] [--no-voxcpm] [--no-stt]"
      echo "  --voxcpm      Install the optional VoxCPM2 engine package (default)"
      echo "  --no-voxcpm   Skip the optional VoxCPM2 engine package"
      echo "  --stt         Install the optional faster-whisper STT engine + default model (default)"
      echo "  --no-stt      Skip the STT engine package and model"
      exit 0
      ;;
    *) echo "Unknown argument: $arg" >&2; exit 2 ;;
  esac
done

echo "==> Qwen3-TTS Studio installer"
echo "    Project: $ROOT"

# ---------------------------------------------------------------- prerequisites
missing=()
for cmd in ffmpeg node npm; do
  command -v "$cmd" >/dev/null 2>&1 || missing+=("$cmd")
done
if [ "${#missing[@]}" -gt 0 ]; then
  echo "ERROR: missing required commands: ${missing[*]}" >&2
  echo "Install them with your package manager (FFmpeg, Node.js 20+ with npm) and re-run." >&2
  exit 1
fi
echo "    ffmpeg: $(ffmpeg -version | head -1)"
echo "    node:   $(node --version) / npm $(npm --version)"

# ------------------------------------------------------------------- python env
if [ -x "$ROOT/.venv/bin/python" ] && "$ROOT/.venv/bin/python" -c 'import sys; assert sys.version_info[:2] == (3, 12)' >/dev/null 2>&1; then
  echo "==> Reusing existing Python 3.12 venv at .venv"
else
  rm -rf "$ROOT/.venv"
  if command -v uv >/dev/null 2>&1; then
    echo "==> Creating Python 3.12 venv with uv"
    uv venv --python 3.12 "$ROOT/.venv"
  elif command -v python3.12 >/dev/null 2>&1; then
    echo "==> Creating Python 3.12 venv with python3.12 -m venv"
    python3.12 -m venv "$ROOT/.venv"
  else
    echo "ERROR: need uv or python3.12 on PATH to create the isolated Python 3.12 environment." >&2
    echo "Install uv (https://docs.astral.sh/uv/) or Python 3.12 and re-run." >&2
    exit 1
  fi
fi

PY="$ROOT/.venv/bin/python"
echo "==> Installing pinned Python dependencies (CPU PyTorch 2.9.1+cpu, qwen-tts 0.1.1)"
if command -v uv >/dev/null 2>&1; then
  uv pip install --python "$PY" --no-deps \
    --index-strategy unsafe-best-match \
    --extra-index-url https://download.pytorch.org/whl/cpu \
    -r "$ROOT/requirements.lock.txt"
else
  "$PY" -m pip install --no-deps \
    --extra-index-url https://download.pytorch.org/whl/cpu \
    -r "$ROOT/requirements.lock.txt"
fi
"$PY" - <<'PYCHECK'
import torch, qwen_tts, fastapi, transformers, soundfile
print(f"    torch {torch.__version__} (cuda available: {torch.cuda.is_available()})")
print(f"    transformers {transformers.__version__} / qwen-tts {qwen_tts.__version__ if hasattr(qwen_tts, '__version__') else '0.1.1'}")
PYCHECK

# ------------------------------------------------- optional second engine
if [ "$NO_VOXCPM" -eq 1 ]; then
  echo "==> Skipping optional VoxCPM2 engine package (--no-voxcpm)"
else
  echo "==> Installing optional VoxCPM2 engine (voxcpm 2.0.3, --no-deps: the heavy extras are not needed)"
  if command -v uv >/dev/null 2>&1; then
    uv pip install --python "$PY" --no-deps voxcpm==2.0.3
  else
    "$PY" -m pip install --no-deps voxcpm==2.0.3
  fi
  "$PY" -c "from voxcpm import VoxCPM; print('    voxcpm engine importable:', VoxCPM.__name__)"
fi

# ------------------------------------------------- optional STT engine
if [ "$NO_STT" -eq 1 ]; then
  echo "==> Skipping optional speech-to-text engine (--no-stt)"
else
  echo "==> Installing optional STT engine (faster-whisper 1.2.1 + ctranslate2 4.9.5 + av 19.1.0, --no-deps)"
  if command -v uv >/dev/null 2>&1; then
    uv pip install --python "$PY" --no-deps faster-whisper==1.2.1 ctranslate2==4.9.5 av==19.1.0
  else
    "$PY" -m pip install --no-deps faster-whisper==1.2.1 ctranslate2==4.9.5 av==19.1.0
  fi
  "$PY" -c "from faster_whisper import WhisperModel; print('    faster-whisper engine importable:', WhisperModel.__name__)"
fi

# --------------------------------------------------------------------- frontend
echo "==> Installing frontend dependencies and building UI"
cd "$ROOT/frontend"
if [ -f package-lock.json ]; then
  npm ci --no-audit --no-fund
else
  npm install --no-audit --no-fund
fi
npm run build
cd "$ROOT"

# ----------------------------------------------------------------------- models
if [ "$SKIP_MODELS" -eq 1 ]; then
  echo "==> Skipping model download (--skip-models)"
else
  echo "==> Models"
  if [ "$ALL_MODELS" -eq 1 ]; then
    "$PY" scripts/download_models.py --all-models
  else
    "$PY" scripts/download_models.py
  fi
  if [ "$NO_STT" -ne 1 ]; then
    "$PY" scripts/download_models.py --stt
  fi
fi

echo
echo "==> Install complete."
echo "    List models:   .venv/bin/python scripts/download_models.py --list"
echo "    Start app:     ./start.sh    ->  http://localhost:8000"
echo "    Dev mode:      ./scripts/dev.sh (backend :8000 + Vite :5173)"
