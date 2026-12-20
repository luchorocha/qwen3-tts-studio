#!/usr/bin/env bash
# Production-style launcher: builds nothing, serves the built UI + API at
# http://localhost:8000 (override with PORT / HOST).
#
# Usage:
#   ./start.sh                 # loopback only (default, unchanged behavior)
#   ./start.sh --lan           # reachable from phones on your LAN + QR code
#   ./start.sh --https         # TLS via mkcert/openssl (or TLS_CERT/TLS_KEY)
#   ./start.sh --lan --https   # both
#   ./start.sh --qr            # print the QR code even on loopback
#
# Runtime is fully offline: local model directories + HF offline flags.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

# --------------------------------------------------------------------------- #
# CLI flags (parsed before any exports so env vars still win where sensible)
# --------------------------------------------------------------------------- #
WANT_LAN=0
WANT_HTTPS=0
WANT_QR=0
while [ $# -gt 0 ]; do
  case "$1" in
    --lan) WANT_LAN=1 ;;
    --https) WANT_HTTPS=1 ;;
    --qr) WANT_QR=1 ;;
    -h|--help)
      sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'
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
if [ ! -f "$ROOT/frontend/dist/index.html" ]; then
  echo "ERROR: frontend/dist not built. Run ./scripts/install.sh (or: cd frontend && npm ci && npm run build)." >&2
  exit 1
fi
if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "WARNING: ffmpeg not found on PATH. Uploading reference audio will fail until FFmpeg is installed." >&2
fi

# HOST given in the environment always wins; --lan only sets the default.
if [ -n "${HOST:-}" ]; then
  :
elif [ "$WANT_LAN" -eq 1 ]; then
  HOST="0.0.0.0"
else
  HOST="127.0.0.1"
fi
export HOST
export PORT="${PORT:-8000}"

# --------------------------------------------------------------------------- #
# TLS (--https): use TLS_CERT/TLS_KEY if provided, otherwise mint/reuse a
# certificate in data/certs/ (mkcert preferred; openssl fallback with SANs
# covering localhost + detected LAN/Tailscale addresses).
# --------------------------------------------------------------------------- #
UVICORN_TLS_ARGS=()
if [ "$WANT_HTTPS" -eq 1 ]; then
  CERT_DIR="${QWEN_TTS_DATA_DIR:-$ROOT/data}/certs"
  TLS_CERT_OUT="${TLS_CERT:-}"
  TLS_KEY_OUT="${TLS_KEY:-}"

  if [ -n "$TLS_CERT_OUT" ] && [ -n "$TLS_KEY_OUT" ]; then
    if [ ! -r "$TLS_CERT_OUT" ] || [ ! -r "$TLS_KEY_OUT" ]; then
      echo "ERROR: TLS_CERT/TLS_KEY set but not readable: $TLS_CERT_OUT / $TLS_KEY_OUT" >&2
      exit 1
    fi
    echo "==> TLS: using provided certificate $TLS_CERT_OUT"
  else
    mkdir -p "$CERT_DIR"
    LAN_IP="$("$ROOT/.venv/bin/python" -c 'import sys; sys.path.insert(0,"scripts"); from show_qr import detect_lan_ip; print(detect_lan_ip() or "")' 2>/dev/null || true)"
    TS_IP="$("$ROOT/.venv/bin/python" -c 'import sys; sys.path.insert(0,"scripts"); from show_qr import tailscale_info; i=tailscale_info(); print(",".join(i["ips"]) if i["ips"] else "")' 2>/dev/null || true)"
    SAN_RECORD="$CERT_DIR/san.txt"
    SAN_CURRENT="localhost,127.0.0.1,::1${LAN_IP:+,$LAN_IP}${TS_IP:+,$TS_IP}"

    TLS_CERT_OUT="$CERT_DIR/cert.pem"
    TLS_KEY_OUT="$CERT_DIR/key.pem"
    need_gen=0
    if [ ! -r "$TLS_CERT_OUT" ] || [ ! -r "$TLS_KEY_OUT" ]; then
      need_gen=1
    elif [ -f "$SAN_RECORD" ] && [ "$(cat "$SAN_RECORD")" != "$SAN_CURRENT" ]; then
      # The laptop changed Wi-Fi IP: old SANs no longer cover it.
      echo "==> TLS: network changed, regenerating certificate for: $SAN_CURRENT"
      need_gen=1
    fi

    if [ "$need_gen" -eq 1 ]; then
      SAN_LIST="DNS:localhost,IP:127.0.0.1,IP:::1"
      OLD_IFS="$IFS"; IFS=','
      for addr in $SAN_CURRENT; do
        case "$addr" in
          localhost|127.0.0.1|::1) ;;
          *.*.*.*) SAN_LIST="$SAN_LIST,IP:$addr" ;;
          *:*) SAN_LIST="$SAN_LIST,IP:$addr" ;;
          "") ;;
          *) SAN_LIST="$SAN_LIST,DNS:$addr" ;;
        esac
      done
      IFS="$OLD_IFS"

      if command -v mkcert >/dev/null 2>&1; then
        echo "==> TLS: generating trusted certificate with mkcert"
        mkcert -install >/dev/null 2>&1 || true
        # mkcert writes into CWD; generate then move into place.
        ( cd "$CERT_DIR" && mkcert -cert-file cert.pem -key-file key.pem \
            localhost 127.0.0.1 ::1 ${LAN_IP:+"$LAN_IP"} ${TS_IP:+"$TS_IP"} ) >/dev/null 2>&1
      fi
      if [ ! -r "$TLS_CERT_OUT" ]; then
        echo "==> TLS: generating self-signed certificate with openssl"
        openssl req -x509 -newkey rsa:2048 -nodes -days 365 \
          -keyout "$TLS_KEY_OUT" -out "$TLS_CERT_OUT" \
          -subj "/CN=qwen3-tts-studio" \
          -addext "subjectAltName=$SAN_LIST" >/dev/null 2>&1
      fi
      printf '%s' "$SAN_CURRENT" > "$SAN_RECORD"
    else
      echo "==> TLS: reusing certificate in $CERT_DIR"
    fi
    echo "==> TLS: $TLS_CERT_OUT (browsers may warn until you trust the CA; tailscale serve avoids this)"
  fi
  UVICORN_TLS_ARGS=(--ssl-certfile "$TLS_CERT_OUT" --ssl-keyfile "$TLS_KEY_OUT")
fi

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

SCHEME="http"
[ "${#UVICORN_TLS_ARGS[@]}" -gt 0 ] && SCHEME="https"

echo "==> Qwen3-TTS Studio"
echo "    URL:    ${SCHEME}://localhost:${PORT}  (listening on ${HOST}:${PORT})"
echo "    Data:   ${QWEN_TTS_DATA_DIR:-$ROOT/data}"
echo "    Models: ${QWEN_TTS_MODELS_DIR:-$HOME/.local/share/qwen3-tts/models}"
echo "    Threads: ${QWEN_TTS_THREADS} | Device: ${QWEN_TTS_DEVICE} | Offline mode: on"
if [ "$HOST" = "0.0.0.0" ]; then
  echo "    WARNING: --lan exposes this server to your whole local network."
  echo "             There is NO authentication — use a trusted Wi-Fi or Tailscale only."
fi
echo "    Press Ctrl+C to stop."

# QR code for phones (--lan implies it; --qr forces it).
if [ "$WANT_QR" -eq 1 ] || [ "$HOST" = "0.0.0.0" ]; then
  if [ -x "$ROOT/.venv/bin/python" ]; then
    QR_PY="$ROOT/.venv/bin/python"
  else
    QR_PY="python3"
  fi
  "$QR_PY" "$ROOT/scripts/show_qr.py" --port "$PORT" --scheme "$SCHEME" || true
fi

exec "$ROOT/.venv/bin/python" -m uvicorn app.main:app \
  --app-dir "$ROOT/backend" \
  --host "$HOST" \
  --port "$PORT" \
  --workers 1 \
  ${UVICORN_TLS_ARGS[@]+"${UVICORN_TLS_ARGS[@]}"}
