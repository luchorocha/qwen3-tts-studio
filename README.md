# Qwen3-TTS Studio

A fully local voice-cloning and expressive multi-character dialogue web app built on the official
[Qwen3-TTS](https://github.com/QwenLM/Qwen3-TTS) implementation (Apache-2.0 models). No cloud APIs, no
subscriptions, no telemetry: after the one-time dependency/weight download, the app runs completely offline
on CPU and serves its UI at **http://localhost:8000**.

- **Backend:** Python 3.12 + FastAPI, SQLite + filesystem persistence, FFmpeg/soundfile audio.
- **Inference:** isolated worker subprocess that loads one official Qwen3-TTS model at a time, runs one job
  at a time from a persistent queue, and reports live progress, timings and memory metrics.
- **Frontend:** React + TypeScript + Vite (static build served by FastAPI, no external CDNs/fonts).

> **Honest emotion-direction limitation.** The Base voice-cloning models (`0.6B-Base`, `1.7B-Base`) have **no
> instruction channel**. Asking for "fear" or "whisper" on a cloned voice only selects a reference variant
> tagged with that emotion/delivery (if you uploaded one); otherwise the default reference is used and the
> requested direction is not applied — the UI tells you when that happens. Genuine natural-language
> instructions are supported by the optional **`Qwen3-TTS-12Hz-1.7B-CustomVoice`** preset-speaker mode
> (9 built-in speakers). See [docs/VALIDATION.md](docs/VALIDATION.md) for measured results.

## Quick start

Requirements: Linux x86_64, curl, Git, Bash, FFmpeg, Node.js 20+ / npm, `uv` (or Python 3.12), ~15 GB free disk for all
models (~2.5 GB for the default model only), 16 GB RAM recommended for 0.6B (24+ GB for 1.7B models).

Run as your normal user:

```sh
curl -fsSL https://raw.githubusercontent.com/luuchorocha/qwen3-tts-studio/main/install.sh | sh
```

This clones the project into `~/.local/share/qwen3-tts-studio`, installs dependencies, builds the UI
and downloads the default model. Start it with `~/.local/share/qwen3-tts-studio/start.sh` and open
[localhost:8000](http://localhost:8000).

To defer the model download, replace `| sh` with `| sh -s -- --skip-models`. To choose a different
location, use `| QWEN_TTS_INSTALL_DIR="$HOME/studio" sh`. Rerunning setup reuses the checkout
without pulling updates.

### Install from an existing checkout

```bash
cd qwen3-tts-studio
./scripts/install.sh            # creates .venv (Python 3.12), installs pinned CPU deps, builds UI, downloads default model
./start.sh                      # -> http://localhost:8000
```

Useful installer variants:

```bash
./scripts/install.sh --skip-models       # do not download the default model yet
./scripts/install.sh --all-models        # download all three registered models (~12 GB)
.venv/bin/python scripts/download_models.py --list                  # installed state + sizes
.venv/bin/python scripts/download_models.py --models Qwen3-TTS-12Hz-1.7B-CustomVoice
```

Development mode (backend auto-reload on :8000 + Vite HMR on :5173):

```bash
./scripts/dev.sh
```

### Recommended CPU threads

By default the worker uses **one thread per logical CPU** (`nproc`, 16 on the target Ryzen 7 7730U) as
requested. On this laptop 8 threads (one per physical core) benchmarks ~1.5–2× faster per generation because
PyTorch's SMT contention outweighs the extra logical cores. You can override it at launch:

```bash
QWEN_TTS_THREADS=8 ./start.sh
```

The System page shows the configured thread count; the validation run used 8 threads for speed.

## Public API

Read the [API guide with curl examples](docs/API.md) or download [openapi.json](openapi.json).
With the studio running, open [Swagger UI](http://localhost:8000/docs),
[ReDoc](http://localhost:8000/redoc) or the [live schema](http://localhost:8000/openapi.json).
The API has no authentication. Keep it on localhost unless you provide access controls.

## Features

The theme menu in the header defaults to **Auto**, which follows your browser’s system color preference as it changes. Choose **Light** or **Dark** to save an override in this browser.

### Studio (single line)
- Choose **Cloned voice (Base)** or **Preset speaker + instructions (CustomVoice 1.7B)**.
- Languages: Spanish (default), Auto, English, Chinese, Japanese, Korean, German, French, Italian,
  Portuguese, Russian.
- Emotion and delivery presets; live explanation of what will actually happen:
  - Base: shows the auto-selected/tagged reference variant, or warns that no variant matches and the
    default reference will be used with **no native instruction**.
  - CustomVoice: shows the exact natural-language instruction that will be sent.
- Advanced sampling parameters (temperature, top-k, top-p, repetition penalty, max new tokens, subtalker
  params, `do_sample`) and optional seed.
- Live progress (stage + token-based progress bar), per-stage timings, RTF, peak RSS and WAV playback/download.
- Recent single lines list; one-click regenerate.

### Voices
- Record a reference from your microphone on localhost or HTTPS. Stop and preview it before saving, or remove it to try again. Recording stops automatically at 60 seconds.
- Voice profiles with name, speaker name, description, primary language, transcript and multiple reference
  recordings.
- Upload formats: WAV, MP3, M4A, FLAC, OGG, WebM, AAC, OPUS (max 100 MB; normalized with FFmpeg to mono
  24 kHz PCM16 WAV; 0.5–120 s accepted, 3–15 s recommended).
- Per-reference emotion tag and delivery tag (used for Base variant selection), default flag, x-vector-only
  fallback mode (lower fidelity, ignores transcript), editable transcripts, preview and delete.
- A typical expressive clone setup: one neutral reference as default, plus whisper/fear/shout takes tagged
  with the matching delivery/emotion. When you request that direction, the tagged take is used as the
  reference (same speaker, different performance).

### Dialogues
- Projects with a title/description, base model choice, configurable silence between lines and per-character
  palette.
- Characters can be backed by a **cloned voice profile** (Base model) or a **CustomVoice preset speaker**
  (genuine instructions). Both can be mixed in one project; the worker unloads one model before loading the
  next and groups queued jobs per model to minimize reloads.
- Ordered lines with character, text, language, emotion, delivery, optional seed; autosave with debounce;
  reorder up/down; per-line generate/regenerate; per-line status and progress; inline audio preview.
- "Generate all missing" and "Regenerate all"; combine all lines with configurable silence into one WAV and
  export a ZIP containing `dialogue.wav`, every individual line (`lines/NN_character.wav`), `manifest.json`
  and `README.txt`. Export history is kept per project.

### History
- Every generation (single or dialogue line) with filters, parameters, timings, peak RSS, audio player,
  download, regenerate and delete. Regenerating keeps the previous take until you delete it.

### System
- Machine RAM/CPU/disk, worker state (loaded model, device, dtype, torch version, RSS/peak RSS), queue counts
  and active job, model manager (installed state, download command, load/unload into RAM; refuses to switch
  while jobs are queued/running), and the tail of the worker log.

## Models

| Model ID | Kind | Clone | Native instructions | Approx. download | Peak RSS (observed) | Notes |
|---|---|---:|---:|---:|---:|---|
| `Qwen3-TTS-12Hz-0.6B-Base` | Base | yes | no | 2.5 GB | ~5.7–7.6 GB | Default; fastest |
| `Qwen3-TTS-12Hz-1.7B-Base` | Base | yes | no | 4.5 GB | ~11.5 GB | Optional higher quality; ~1.7× slower |
| `Qwen3-TTS-12Hz-1.7B-CustomVoice` | CustomVoice | no | yes (9 preset speakers) | 4.5 GB | ~11.7 GB | Genuine emotion/delivery instructions |

`Qwen3-TTS-12Hz-0.6B-CustomVoice` is intentionally not selectable: its `generate_custom_voice` forces
`instruct=None` (no native instruction) and it cannot clone voices, so it offers nothing this app needs.
Upstream issue QwenLM/Qwen3-TTS#281 confirms 12 Hz Base models are not trained for instruction-guided cloning.

Model weights are stored **outside the repository** in `~/.local/share/qwen3-tts/models` (override with
`QWEN_TTS_MODELS_DIR`). The runtime forces `HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`,
`HF_DATASETS_OFFLINE=1` and loads models from those local directories only.

Preset speakers for CustomVoice 1.7B: `Vivian`, `Serena`, `Uncle_Fu`, `Dylan`, `Eric`, `Ryan`, `Aiden`,
`Ono_Anna`, `Sohee`.

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `HOST` | `127.0.0.1` | Bind address for `start.sh` / API |
| `PORT` | `8000` | Port for `start.sh` / API |
| `QWEN_TTS_DATA_DIR` | `<repo>/data` | SQLite DB, uploads, generated WAVs, exports, logs |
| `QWEN_TTS_MODELS_DIR` | `~/.local/share/qwen3-tts/models` | Local model weight directories |
| `QWEN_TTS_THREADS` | `nproc` (16 here) | PyTorch CPU intra-op threads (try `8` on 8C/16T CPUs) |
| `QWEN_TTS_DEVICE` | `cpu` | `cpu` (tested). `cuda`/`rocm`/`auto` are accepted but fall back to CPU if no working GPU kernel passes a smoke test |
| `QWEN_TTS_FAKE_ENGINE` | `0` | `1` = deterministic fake audio engine for automated UI/API tests (never for real use) |

No system packages, drivers, or system Python packages are modified by this project.

## Data & persistence

```
data/
  app.db                  # SQLite: voices, references, generations, projects, characters, lines, exports
  voices/<voice_id>/...   # original uploads + normalized 24 kHz references
  audio/<generation_id>.wav
  exports/<export_id>/    # dialogue.wav + session.zip
  logs/worker.log         # inference worker stderr (model/library logs)
```

SQLite uses foreign keys and WAL-free simple transactions with a 30 s busy timeout. On startup, jobs that
were `generating` when the process died are marked `error` ("Interrupted by application restart") and queued
jobs remain queued; completed voices, references, projects, lines, exports and history are preserved.

## Project layout

```
start.sh                    Production launcher (offline env, single uvicorn worker)
scripts/install.sh          Reproducible installer (venv, pinned deps, UI build, model download)
scripts/dev.sh              Dev mode (uvicorn --reload + Vite)
scripts/download_models.py  Model download / verification
scripts/validate.py         End-to-end validation harness (writes docs/validation/)
requirements.txt            Top-level dependencies (documentation)
requirements.lock.txt       Exact frozen Python dependency lock
backend/app/                FastAPI app: config, db, audio, directions, validation, services, queue, routes
backend/worker/             Isolated worker: JSONL protocol (main.py) + inference engine (engine.py)
backend/tests/              pytest suite (uses fake engine, isolated temp dirs)
frontend/                   React + TypeScript + Vite UI (src/pages, src/components)
docs/                       VALIDATION.md (measured results), TROUBLESHOOTING.md, validation artifacts
```

## Testing

```bash
cd backend && ../.venv/bin/python -m pytest tests -q     # 9 tests, fake engine, ~5 s
QWEN_TTS_THREADS=8 .venv/bin/python scripts/validate.py  # real models, full matrix, ~10–15 min
```

See [docs/VALIDATION.md](docs/VALIDATION.md) for the latest validation run (audio samples, metrics, honest
findings) and [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) for common issues.

## License & attribution

Uses the official `qwen-tts` Python package and Qwen3-TTS model weights (Apache-2.0). Qwen3-TTS is developed
by the Qwen team at Alibaba. This app is an independent local front-end/backend around those models.

## GitHub Pages site

The static site in `site/` presents the studio, plays pre-generated samples and offers
the OpenAPI download. It does not run the Python backend. Preview with Python 3:

```sh
./scripts/build-site.sh
python3 -m http.server 8080 --bind 127.0.0.1 --directory _site
```

Open [the preview](http://127.0.0.1:8080). The build copies the schema and selected
validation clips into `_site/` and derives waveform peaks from the WAV data.

To publish later, include the site, build script, workflow, `docs/API.md` and
`openapi.json` on the default branch. Choose **GitHub Actions** under **Settings → Pages**
and run **Actions → Publish studio site → Run workflow**. Deployment is manual.
The default project URL is `https://luuchorocha.github.io/qwen3-tts-studio/`.
