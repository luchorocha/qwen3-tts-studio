# Qwen3-TTS Studio HTTP API

Start the application with `./start.sh`. The default origin is `http://127.0.0.1:8000`.
All application routes use the `/api` prefix. Returned audio and download URLs are relative to the origin.

| Resource | Purpose |
| --- | --- |
| [Swagger UI](http://127.0.0.1:8000/docs) | Try requests against your running studio. Changes affect your local data. |
| [ReDoc](http://127.0.0.1:8000/redoc) | Browse operations and request models. |
| [Live OpenAPI JSON](http://127.0.0.1:8000/openapi.json) | Import the running server's schema into a client (OpenAPI 3.1, version 1.1.0). |
| [Repository OpenAPI JSON](../openapi.json) | Inspect the contract offline without starting the server. |

The interactive pages load browser assets from CDNs. The API and JSON schema work offline with installed models.

**Access** — The server has no authentication. Anyone who can reach it can read recordings,
run jobs and delete data. Keep the default loopback binding or put authentication and TLS in front of it.

## Conventions

- **IDs** are 32-character hex strings, returned by create/list calls and reused in paths.
  Timestamps are ISO 8601 UTC.
- **Vocabularies are canonicalised case-insensitively.** `language` (`"spanish"`)
  and `preset_speaker` (`"ryan"`) are accepted and stored canonically
  (`Spanish`, `Ryan`); unknown values fail with 400. The canonical lists live in
  `GET /api/options` — call it first instead of hard-coding values.
- **Errors** look like `{"detail": "…"}`: 400 validation/semantic problems,
  404 missing resource or file, 409 conflicts with active work (e.g. editing a
  generating line, switching models with a busy queue), 413 uploads over
  100 MB, 500/503 worker problems. Malformed request *shapes* (missing fields,
  wrong types, out-of-range numbers) use FastAPI's 422 body instead.
- **Audio streams support HTTP Range** (206), so `<audio>` seeking works.
  Add `?download=1` to any audio endpoint for an attachment download.
- **Lists:** generations paginate with `limit` (1–200, default 50) / `offset`
  and return `{items, total}`; voices and projects return plain arrays and
  accept a `q` substring search (projects also accept `limit`/`offset`).

## Generation model (read this first)

Speech jobs are **asynchronous** and run **one at a time** in a single worker
with one model in RAM. On CPU expect roughly 6–14× real time plus a possible
model load, so a line can take a minute or more. Submitting returns **201**
with the job in `queued` state — that is acceptance, not completion.

Poll `GET /api/generations/{id}` until `status` is `done` (then use
`audio_url`) or `error` (read `error`). Two conveniences:

- `?wait_seconds=N` (0–600) on `POST /api/generations` and on
  `GET /api/generations/{id}` long-polls in a single request and returns the
  final state.
- `POST /api/generations/{id}/cancel` cancels a still-queued job (ends as
  `error`/`stage=cancelled`; a dialogue line resets to `pending`). A job the
  worker already claimed cannot be cancelled (409) — wait, then delete.

Re-submitting the same request always creates a **new** job (no idempotency
keys). `POST /api/generations/{id}/regenerate` replays a finished take with
its original parameters as a fresh standalone job.

### Emotion & delivery: what actually happens per engine

| Engine | `emotion`/`delivery` effect |
| --- | --- |
| CustomVoice preset speakers | Built into a real instruction (`effective_instruction` on the generation shows exactly what was sent) |
| VoxCPM2 clones | Sent as a native `(style)` prefix |
| Qwen Base clones | **No instruction channel.** Only selects a reference recording tagged with matching `emotion_tag`/`delivery_tag`, else the voice's default reference |

## Clone a voice and download speech

This Bash example requires curl, jq, the default 0.6B Base model and a local
`sample.wav` you have permission to use. Replace the transcript with the exact spoken words.
For best results, record 3–15 seconds of clean speech.

```bash
set -euo pipefail
base=http://127.0.0.1:8000
curl -fsS "$base/api/health"
curl -fsS "$base/api/options" | jq '.models[] | {id, installed}'

voice=$(curl -fsS "$base/api/voices" \
  -F 'name=Ana' -F 'language=Spanish' \
  -F 'transcript=Hola, esta es una muestra de mi voz.' \
  -F 'file=@sample.wav' | jq -er '.id')

body=$(jq -n --arg voice "$voice" \
  '{voice_id:$voice, language:"Spanish", text:"Hoy vamos a contar una historia."}')
id=$(curl -fsS "$base/api/generations" -H 'Content-Type: application/json' \
  -d "$body" | jq -er '.id')

while true; do
  job=$(curl -fsS "$base/api/generations/$id")
  case $(jq -r '.status' <<<"$job") in
    queued|generating) sleep 2 ;;
    done) curl -fsS "$base$(jq -er '.audio_url' <<<"$job")" -o speech.wav; break ;;
    error) jq -r '.error' <<<"$job" >&2; exit 1 ;;
    *) echo "Unexpected job status" >&2; exit 1 ;;
  esac
done
```

Shorter equivalent of the loop (single long-polling request):

```bash
job=$(curl -fsS "$base/api/generations/$id?wait_seconds=600")
jq -e '.status == "done"' <<<"$job" >/dev/null && \
  curl -fsS "$base$(jq -er '.audio_url' <<<"$job")" -o speech.wav
```

A successful submission returns HTTP 201 and a job ID. Keep the ID to resume polling
after a disconnect. Use `GET /api/generations?limit=20&offset=0` for history
(`items` and `total`); filters: `kind` (`single`/`line`), `status`, `voice_id`,
`project_id`, `line_id` (all takes of one dialogue line), `model_id`, and `q`
(case-insensitive search over the synthesized text).

## Endpoint reference

### System (`/api/options`, `/api/health`, `/api/system/*`)

| Method & path | Purpose |
| --- | --- |
| `GET /api/options` | Languages, emotion/delivery presets (with expanded instructions), preset speakers, default sampling params + allowed ranges, model registry with installed/available state, app-wide default Base model. **Call this first.** |
| `GET /api/health` | Lightweight liveness + queue snapshot (`queued_count`, `active_generation_id`, progress/stage). Safe to poll every second. |
| `GET /api/system/status` | Full host CPU/RAM/disk + worker state + queue + models. Heavier (disk scan) — fetch on demand, not in a poll loop. |
| `POST /api/system/load-model` | `{"model_id": …, "action": "load"\|"unload"}` — switch the in-RAM model. 409 while anything is queued/generating; 400 for unknown/not-installed/missing engine package (message includes the fix command). |
| `POST /api/system/default-base-model` | `{"model_id": …}` — persist the default cloning engine (Base models only, must be installed). |
| `GET /api/system/worker-log?lines=50` | Tail (1–500 lines) of the worker stderr log — first stop when a generation fails inside the engine. |

### Voices (`/api/voices`, `/api/references`)

All uploads are `multipart/form-data`. Audio must decode to 0.5–120 s
(3–15 s recommended), max 100 MB; formats: WAV, MP3, M4A, FLAC, OGG, WebM,
AAC, OPUS. Files are normalised to mono 24 kHz PCM16 WAV server-side.

| Method & path | Purpose |
| --- | --- |
| `GET /api/voices?q=` | All profiles (newest first) with nested references; `q` searches name/speaker/description. |
| `POST /api/voices` | Create profile. Fields: `name` (required), `description`, `speaker_name`, `language`, and optionally a first reference: `file`, `transcript`, `emotion_tag`, `delivery_tag`, `is_default` (`"true"` by default here), `x_vector_only`. A bad audio file rolls the whole creation back. |
| `GET /api/voices/{voice_id}` | One profile with its references (default first). |
| `PATCH /api/voices/{voice_id}` | Partial update of `name`/`description`/`speaker_name`/`language`. |
| `DELETE /api/voices/{voice_id}` | Delete profile and its files. |
| `GET /api/voices/{voice_id}/references` | Just the references of one voice. |
| `POST /api/voices/{voice_id}/references` | Add a take: `file` (required), `transcript`, `emotion_tag`, `delivery_tag`, `is_default` (`"false"` default), `x_vector_only`. Tag expressive takes here — this is what Qwen Base direction selection matches against. |
| `GET /api/references/{ref_id}` | One reference's metadata (incl. `voice_name`). |
| `PATCH /api/references/{ref_id}` | JSON partial update: `transcript`, `emotion_tag`, `delivery_tag`, `is_default`, `x_vector_only`. Retagging changes future auto-selection. |
| `DELETE /api/references/{ref_id}` | Delete the recording; oldest remaining take becomes default if needed. |
| `GET /api/references/{ref_id}/audio` | Stream the normalised WAV. |

### Generations (`/api/generations`)

| Method & path | Purpose |
| --- | --- |
| `POST /api/generations` | Queue speech. JSON: `text` (required, ≤800 chars) plus **either** `voice_id` (cloning; optional `reference_id` to pin a take) **or** `preset_speaker`; optional `model_id`, `language` (default Spanish), `emotion`, `delivery`, `params`, `seed`. `?wait_seconds=` long-polls. |
| `GET /api/generations` | History with the filters listed above. |
| `GET /api/generations/{gen_id}` | One job: status/progress/stage, timings, RTF, tokens, peak RSS, `effective_instruction`, `error`, `audio_url` when done. `?wait_seconds=` long-polls. |
| `POST /api/generations/{gen_id}/cancel` | Cancel while `queued` (409 once generating/done/error). |
| `POST /api/generations/{gen_id}/regenerate` | New standalone job replaying this take's parameters. |
| `DELETE /api/generations/{gen_id}` | Delete a finished take + WAV (409 while active). |
| `GET /api/generations/{gen_id}/audio` | Stream the WAV (404 until `done`); `?download=1` for attachment. |

Preset-speaker example (install the 1.7B CustomVoice model first; speaker ids
are in `GET /api/options`):

```json
{"preset_speaker":"Ryan","language":"English","text":"Welcome to the studio."}
```

Sampling `params` is a typed object, merged over the defaults from
`GET /api/options` — omit keys freely. Ranges (422 if violated, 400 for
unknown keys): `temperature` 0.05–2.0, `top_k` 0–200, `top_p` 0.05–1.0,
`repetition_penalty` 0.8–2.0, `max_new_tokens` 32–4096,
`subtalker_temperature` 0.05–2.0, `subtalker_top_k` 0–200,
`subtalker_top_p` 0.05–1.0, plus booleans `do_sample`/`subtalker_dosample`.
VoxCPM2 ignores sampling params (fixed guidance settings) but honours `seed`.
For cloning you may also pin the reference explicitly:
`"reference_id": "<id from the voice's references>"` — otherwise the
emotion/delivery-tagged take (or the default) is auto-selected.

### Transcription (`/api/transcribe`) — speech-to-text

Local faster-whisper (CTranslate2 int8) running in the shared worker — serialized with TTS jobs:
a running generation finishes first, transcribing unloads the TTS model (it reloads on the next
job). Install a model first (`stt_models` in `GET /api/options`;
`scripts/download_models.py --models faster-whisper-small`).

| Method & path | Purpose |
| --- | --- |
| `POST /api/transcribe` | Multipart upload: `file` (required, ≤100 MB, ≤3600 s decoded), `model_id`, `language` (app name, Whisper code, or empty/`auto`), `word_timestamps`, `vad_filter`, `beam_size`, `transcript` (forced alignment, below). |
| `POST /api/references/{ref_id}/transcribe` | Transcribe a stored reference WAV without re-uploading. Query params as above, plus `save=true` to store the result as the reference transcript, `align_to_saved_transcript=true` to align to the already-stored transcript. |
| `POST /api/generations/{gen_id}/transcribe` | Transcribe a finished take (QA against its script). `align_to_script=true` forced-aligns to the generation's requested `text`. |

Response: `{text, alignment_mode, provided_text, language, language_probability, duration_sec,
segments[{start,end,text,words[{word,start,end,probability}]}], words (flattened),
model_id, load_ms, transcribe_ms, peak_rss_mb, source_type, source_id, applied_to_reference}`.
Build SRT/VTT client-side from segment (or word) times; the UI's Transcribe page does this for you.

**Forced alignment** — supply the known original transcript (`transcript` field) and the returned
`text`/words are yours verbatim: Whisper recognizes the audio only for timing, then word-level
sequence alignment maps each supplied word onto the matched recognized word's span (accents/case/
punctuation-insensitive; substitutions pair up, missed words interpolate between neighbours).
This is the right mode for karaoke highlighting, subtitle timing of a known script, and
timestamping a reference clip whose exact words you typed.

### Dialogue projects (`/api/projects`, `/api/characters`, `/api/lines`, `/api/exports`)

Workflow: create project → add characters → add lines → generate → combine.
Characters bind to **exactly one** voice source — a cloned `voice_id` (uses
the project's Base model) or a `preset_speaker` (CustomVoice) — and both kinds
can mix in one project; the worker swaps models between queued jobs as needed.

| Method & path | Purpose |
| --- | --- |
| `GET /api/projects?q=&limit=&offset=` | Summaries with `character_count`/`line_count`/`done_count`. |
| `POST /api/projects` | `{"title": "First scene", "description": "", "base_model_id": …, "silence_sec": 0.6}` |
| `GET /api/projects/{project_id}` | Full detail: characters, lines (each with `current_generation`, progress, audio links), exports. The dialogue polling target. |
| `PATCH /api/projects/{project_id}` | Partial: `title`, `description`, `base_model_id`, `silence_sec` (0–10). |
| `DELETE /api/projects/{project_id}` | Delete project + exports; generations stay in history, unlinked. |
| `GET /api/projects/{id}/characters` · `POST …/characters` | List cast / add `{"name": "Ana", "voice_id": …}` or `{"name": "Bruno", "preset_speaker": "Ryan"}`. |
| `GET /api/characters/{char_id}` · `PATCH` · `DELETE` | One character; rename/rebind (rebinding resets its lines to `pending`); delete (lines become unassigned). |
| `GET /api/projects/{id}/lines` · `POST …/lines` | Lines in spoken order / append `{"character_id": …, "text": "Hola.", "language": "Spanish", "emotion": …, "delivery": …, "params": {…}}`. Empty text/missing character are OK while drafting. |
| `GET /api/lines/{line_id}` · `PATCH` · `DELETE` | One line; partial edit (any content change clears its current take; 409 while generating); delete (positions re-pack). |
| `POST /api/projects/{id}/lines/reorder` | `{"line_ids": […]}` — exactly the project's line ids, in new order. Returns the project. |
| `POST /api/lines/{line_id}/generate` | Queue one take for a line (400 lists why a line can't generate; 409 if already queued/generating). |
| `POST /api/projects/{id}/generate` | Batch: `{"line_ids": […]?, "only_missing": true}` → `{"generations": […], "skipped": [line_id…]}`. All targets pre-validated (400 queues nothing). |
| `POST /api/projects/{id}/combine` | `{"silence_sec": …?}` → export object. 400 lists line numbers that aren't `done` yet. |
| `GET /api/projects/{id}/exports` · `GET /api/exports/{export_id}` | Export list / one export's metadata + manifest. |
| `GET /api/exports/{export_id}/audio` | Combined `dialogue.wav` (24 kHz mono). |
| `GET /api/exports/{export_id}/download` | ZIP: `dialogue.wav`, `lines/NN_character.wav`, `manifest.json`, `README.txt`. The manifest records per-line text, voice/speaker, instruction, model, duration, generation time and RTF. |

Before combining, poll `GET /api/projects/{project_id}` (or the individual
lines) until every line is `done`. Inline audio on a line is at
`lines[].audio_url`; combined audio/zip URLs are on the export object
(`audio_url`, `zip_url`).

## Errors and schema updates

HTTP errors generally carry a JSON `detail` field. Check invalid settings (400),
missing resources or unavailable audio (404), conflicts with active work (409)
and request validation errors (422). A queued job can fail after submission.
Inspect its `status` and `error` even when polling returns HTTP 200 — a
`done` job that later gets cancelled/overwritten is impossible, but an
`error` job's `error` string (missing reference file, model not installed,
worker crash) is the actionable signal; cross-check
`GET /api/system/worker-log` for engine-side detail.

The OpenAPI schema is generated from the FastAPI app and every operation is
expected to carry a summary, description, typed request/response models and
its error responses — `backend/tests/test_openapi.py` enforces this and
compares the snapshot byte-for-byte. After changing routes or models, run
`.venv/bin/python scripts/export_openapi.py` from the repository root.
