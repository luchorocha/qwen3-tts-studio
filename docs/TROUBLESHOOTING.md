# Troubleshooting

This project keeps everything project-local: `.venv/`, `frontend/node_modules`, `frontend/dist`, `data/`, and
model weights in `~/.local/share/qwen3-tts/models` (override with `QWEN_TTS_MODELS_DIR`). No system Python
packages, GPU drivers, or system services are modified.

## Startup & installation

### `ERROR: .venv not found` or `frontend/dist not built`
Run the installer: `./scripts/install.sh`. To rebuild only the UI:
`cd frontend && npm ci && npm run build`.

### `ERROR: need uv or python3.12 on PATH`
`scripts/install.sh` creates an isolated Python 3.12 venv. This machine's system Python is 3.14, which is
not suitable for the pinned CPU wheels. Install `uv` (https://docs.astral.sh/uv/) or Python 3.12 and re-run.
The installer never upgrades system Python.

### `ERROR: missing required commands: ffmpeg` (or node/npm)
Install FFmpeg and Node.js 20+ with npm using your package manager. FFmpeg is used to decode/normalize
uploads (WAV/MP3/M4A/OGG/WebM/FLAC/AAC/OPUS) to mono 24 kHz PCM16 WAV.

### Port 8000 already in use
Find what is using it and choose another port: `PORT=8001 ./start.sh`. This machine previously ran a Piper
container on `:5000` and Ollama on `:11434`; those are unrelated. The app only needs its configured port.

### `npm ci` works but `esbuild` postinstall warning appears
npm 11 prints an `allowScripts` advisory for esbuild's postinstall; the Vite build still works because the
platform binary package is installed as an optional dependency. No action needed.

### `uv pip install` fails resolving `certifi` / `+cpu` wheels
`scripts/install.sh` already passes `--index-strategy unsafe-best-match --extra-index-url
https://download.pytorch.org/whl/cpu` for uv. If installing manually with uv, include those flags. Do not
replace the CPU wheels with default PyPI GPU wheels unless you intend to use a supported GPU.

## Models

### `Model Qwen3-TTS-12Hz-... is not installed`
Download it (one-time, needs network) while the app is **not** forcing offline mode:

```bash
env -u HF_HUB_OFFLINE -u TRANSFORMERS_OFFLINE .venv/bin/python scripts/download_models.py \
  --models Qwen3-TTS-12Hz-0.6B-Base
```

The app's `start.sh` sets `HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`, `HF_DATASETS_OFFLINE=1`; downloads
must happen through `scripts/download_models.py` without those flags. Verify with
`.venv/bin/python scripts/download_models.py --list` and `--check`.

### `Model VoxCPM2 is not installed`
VoxCPM2 is the optional second engine (not a Qwen model). Download its weights once:

```bash
env -u HF_HUB_OFFLINE -u TRANSFORMERS_OFFLINE .venv/bin/python scripts/download_models.py --models VoxCPM2
```

### `Model VoxCPM2 needs the 'voxcpm' engine package`
The weights are present but the Python package is missing (for example after `./scripts/install.sh --no-voxcpm`
or a recreated `.venv`):

```bash
./scripts/install.sh --voxcpm     # installs voxcpm==2.0.3 with --no-deps
```

Then restart the app. Only the core generation dependencies are installed; the package's heavy extras (Gradio,
ModelScope, datasets, funasr) are deliberately skipped.

### `STT model faster-whisper-... is not installed` (Transcribe page / `/api/transcribe`)
Speech-to-text models are downloaded separately from the TTS models:

```bash
env -u HF_HUB_OFFLINE -u TRANSFORMERS_OFFLINE .venv/bin/python scripts/download_models.py --models faster-whisper-small
```

`--stt` downloads the default model. Larger tiers: `faster-whisper-base` (fast drafts) and
`faster-whisper-large-v3` (best accuracy, ~3.1 GB). Verify with `scripts/download_models.py --list`
(the STT section at the bottom) or `GET /api/options` → `stt_models[].installed`.

### `The faster-whisper engine package is not installed`
The weights are present but the Python packages are missing (for example after
`./scripts/install.sh --no-stt` or a recreated `.venv`). Re-run the installer without `--no-stt`
(it installs `faster-whisper==1.2.1`, `ctranslate2==4.9.5`, `av==19.1.0` with `--no-deps`, like the
VoxCPM2 package), then restart the app.

### Transcription waits / the TTS model unloads during STT
Expected: STT shares the single inference worker with TTS. A running generation finishes first,
transcribing unloads the TTS model to free RAM, and the next generation reloads it on demand.
Watch the queue on the System page or via `GET /api/health`. If recognized text is in the wrong
language, set the language explicitly (e.g. `Spanish`/`es`) instead of Auto — short clips can be
misdetected. Forced alignment always uses your supplied words; if the supplied transcript does not
match the audio, timings interpolate and can look stretched.

`~/.local/share/qwen3-tts/models/VoxCPM2/config.json` was modified
Expected and intentional. The checkpoint ships as `bfloat16`, which this CPU only emulates; on the first load the
worker rewrites `dtype` to `float32` (and `device` to `cpu`) so CPU runs are fast and stable. Re-downloading the
weights resets the file, and the loader will patch it again. On CUDA the loader writes `bfloat16` back.

### Download interrupted / partial directory
Re-run `scripts/download_models.py --models <id>`. It checks for `config.json` + `model.safetensors`
(TTS) or `model.bin` (STT) and resumes/re-downloads as needed. If a directory is corrupt, delete
`~/.local/share/qwen3-tts/models/<model-id>` and run the download again.

### `HF_HUB_OFFLINE=1 is set; unset it for the download step`
Run the download with a clean environment as shown above:
`env -u HF_HUB_OFFLINE -u TRANSFORMERS_OFFLINE .venv/bin/python scripts/download_models.py --models ...`.

### Model switch returns HTTP 409
Model load/unload is refused while any generation is queued or running (the queue uses a single model at a
time). Wait for the queue to drain (System page), then retry. Regenerate/queue happens automatically for each
job; you rarely need to load a model manually.

### Worker says `Inference worker exited unexpectedly`
Check `data/logs/worker.log` (or System → Worker log). The scheduler restarts the worker on the next job.
Common causes: OOM kill (1.7B models need ~11.7 GB peak RSS; 0.6B ~7.6 GB peak; VoxCPM2 ~15.2 GB peak), or a
missing/corrupt model file. Free memory and retry, or stay on `0.6B-Base`. If a stale worker process remains, stop
the app (Ctrl+C) and check `ps -ef | grep worker.main`.

### Why not GPU/ROCm?
The target laptop has an AMD iGPU (`gfx90c`, 8 CUs). Installed PyTorch ROCm wheels detect the device but
kernel launch fails (`hipErrorInvalidDeviceFunction`); forcing other gfx targets fails with missing
`TensileLibrary` for gfx900/gfx906, and newer ROCm 7 wheels also lack gfx90c kernels. CPU is therefore the
tested, stable path (`dtype=torch.float32`, `attn_implementation="sdpa"`). `bf16` on CPU crashed with
torch 2.9.1. Keep `QWEN_TTS_DEVICE=cpu`. Do not change system drivers unless you explicitly intend to.

## Performance & memory

### Generations are slow
CPU inference is inherently slow: expect roughly 6–12× real time for speech duration depending on model,
text and thread count. To speed up: use the default 0.6B Base model; set `QWEN_TTS_THREADS=8 ./start.sh`
(on the 8-core/16-thread Ryzen 7 7730U, 8 threads was faster than 16 in benchmarks); keep lines short
(Qwen3-TTS quality and speed are best for ~2–8 s clips; split long text into dialogue lines); avoid
concurrent heavy CPU work.

### VoxCPM2 generations are much slower / the machine feels loaded
Expected: VoxCPM2 (2.29B) measures roughly **8–14× real time** on this CPU versus ~6× for the Qwen 0.6B Base
model, and peaks around **15.2 GB RSS** (bfloat16 would use ~11 GB but is slower here). Model load alone takes
~35 s the first time. Use it when you want 48 kHz output or real style control on cloned speech; otherwise stay
on the Qwen Base models. Only one model is ever resident, so switching back frees the memory.

### RAM usage keeps growing / switching models seems heavy
The worker unloads the previous model before loading the next, runs `gc.collect()` + `malloc_trim(0)` to
return freed heap arenas to the OS, and groups queued jobs by currently loaded model. Observed RSS: 0.6B
Base ~4.1–7.6 GB, 1.7B CustomVoice ~8–11.7 GB; after unload RSS drops back under ~0.5 GB. Model load is
fast when the OS page cache already holds the weights. If the system OOM-kills the worker, close other apps
or use only the 0.6B Base model.

### Peak RSS vs current RSS in System page
`peak_rss_mb` is the worker process high-water mark since it started (never resets); `rss_mb` is current
resident memory. The worker subprocess's log goes to `data/logs/worker.log`, not the API console.

## Audio input (voice references)

### `FFmpeg could not decode the audio file` / `Uploaded file is empty`
Use a valid audio file in one of the supported extensions (max 100 MB). Convert exotic formats first:
`ffmpeg -i input.xyz -ar 24000 -ac 1 output.wav`.

### `Reference recording is too short` / `too long`
Accepted duration is 0.5–120 s; 3–15 s of clean, single-speaker speech is recommended. Trim long files or
pick a clean segment.

### `sox` warning or missing `sox` binary
The Python `sox` wrapper is installed as a dependency of `qwen-tts`; the app does not call the `sox` CLI for
12 Hz models. Harmless warnings can be ignored. `flash-attn` warnings from `qwen_tts` imports are also
harmless on CPU.

### Cloned voice sounds different from the original / low similarity
Use a clean 5–15 s single-speaker recording with no background music/noise, and fill in the **exact
transcript** of the reference (ICL mode is used when a transcript is present; `x-vector only` ignores it and
is lower fidelity). Reference clips synthesized by another TTS (as used in validation fallback) can clone
well but are not a substitute for your own voice recording.

## Emotion & delivery

### I selected an emotion/delivery for a cloned voice and nothing changed
Expected: Base models (0.6B-Base / 1.7B-Base) have **no instruction input**. The app tries to select a
reference variant tagged with the requested emotion/delivery. If none exists, it uses the default reference
and the Studio shows a warning ("No matching emotion/delivery-tagged reference variant"). Fixes:
1. Upload/record a reference take performed with that emotion/delivery and tag it in the Voices tab (for
   example a whisper take tagged delivery=whisper, or a fearful take tagged emotion=fear). Then re-generate.
2. Use **Preset speaker + instructions** mode (CustomVoice 1.7B, 9 preset speakers) for genuine
   natural-language instructions — it cannot clone your own voice.
3. Download the optional `1.7B-Base` model for somewhat higher cloning quality (still no instructions).

### Preset speaker mode says the model is not installed
Download `Qwen3-TTS-12Hz-1.7B-CustomVoice`:
`.venv/bin/python scripts/download_models.py --models Qwen3-TTS-12Hz-1.7B-CustomVoice` (with HF offline vars
unset).

## Generation & queue

### Generation stuck in `queued`
Check `/api/health` and System → Worker. The scheduler requires the worker subprocess to be alive; if the
worker died it restarts automatically. Check `data/logs/worker.log`. If the generation was `generating` when
the app was stopped, it is marked `error` ("Interrupted by application restart") on next start; press
Regenerate. Queued jobs resume after restart.

### No audio / empty sounding output
Check the waveform yourself; validation uses RMS and duration checks. Very short text can produce very
short audio. Try `max_new_tokens` at the default 1024 (or higher for long lines; max 4096) and shorter
lines. If a take is bad, press Regenerate — sampling is stochastic unless you set a seed.

### Regenerate from History
Regenerating a saved take creates a separate recording using its original settings. It leaves the
dialogue unchanged. To replace a line's current take, regenerate it in the dialogue editor.
Deleting an active generation is refused (HTTP 409).

## Frontend & persistence

### Blank page after updating the frontend
Rebuild: `cd frontend && npm run build` (installer does this). The SPA is served from `frontend/dist` by
FastAPI, with a fallback to `index.html` for client routes.

### Generated audio or library disappeared after moving the project folder
All paths in the DB are absolute (`data/voices/...`, `data/audio/...`). Move the project together with its
`data/` folder or reset the DB if you only want a clean install. The default data dir is `<repo>/data`
(override `QWEN_TTS_DATA_DIR`); models live outside the repo.

### Reset to a clean library
Stop the app and remove `data/` (`rm -rf data`); it is recreated on next start. Remove
`.validation-data/` to discard validation-run state. `docs/validation/` artifacts are kept separately.

### `sqlite3: command not found`
No system sqlite3 CLI is required. Inspect the DB with the project venv if needed:
`.venv/bin/python -c "import sqlite3,json; c=sqlite3.connect('data/app.db'); print(c.execute('select count(*) from generations').fetchone())"`.

### Automated tests
```bash
cd backend && ../.venv/bin/python -m pytest tests -q
```
The suite sets `QWEN_TTS_FAKE_ENGINE=1` and isolated temp dirs via `backend/tests/conftest.py`; it never
touches your real library or loads model weights. Full real-model validation:
`QWEN_TTS_THREADS=8 .venv/bin/python scripts/validate.py`.
