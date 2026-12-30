"""Public OpenAPI metadata shared by the API routes."""
from __future__ import annotations

from .schemas import ErrorResponse

DESCRIPTION = """
Local voice-cloning and expressive text-to-speech studio. Everything runs on
this machine against locally downloaded models — there are no cloud calls and
**no authentication**: anyone who can reach the server can read recordings,
submit work and delete data. Keep the server on loopback (or a trusted private
network / tailnet) unless you put access controls in front of it.

## Quick start

1. Call `GET /api/options` for languages, preset speakers, sampling-parameter
   limits and which models are installed.
2. Either upload a voice with `POST /api/voices` (multipart: `name`, an audio
   `file`, and the exact `transcript`), or install the CustomVoice model and
   pick a `preset_speaker` from `/api/options`.
3. Submit `POST /api/generations` (JSON) with `text` and either `voice_id`
   (cloning) or `preset_speaker`. **201** means the job was accepted into the
   queue — it has *not* necessarily finished.
4. Poll `GET /api/generations/{gen_id}`, or pass `?wait_seconds=N` to long-poll
   the same endpoint in one request. When `status` is `done`, stream
   `audio_url`; when it is `error`, read the `error` field.

## Generation is asynchronous and one job at a time

Jobs run sequentially in a single inference worker (one model in RAM). On CPU
expect roughly **6–14× real time** plus possible model-load time, so a single
line can take a minute or more; queued dialogue lines are grouped per model
to minimise reloads. Resubmitting the same request always creates a *new*
job (no idempotency keys); cancel a still-queued job with
`POST /api/generations/{gen_id}/cancel`, and replay a finished take with
`POST /api/generations/{gen_id}/regenerate`.

## Speech-to-text (transcription)

`POST /api/transcribe` (multipart upload), `POST /api/references/{ref_id}/transcribe`
and `POST /api/generations/{gen_id}/transcribe` run a local faster-whisper
model (CTranslate2 int8, CPU) in the same worker and return the transcript
with **per-word timestamps** plus segments — enough to build karaoke
highlighting or SRT/VTT subtitles client-side. Install a model first
(`scripts/download_models.py --models faster-whisper-small`; see
`stt_models` in `/api/options`). Transcription is serialized with TTS jobs
on the worker: a running generation finishes first, and transcribing
unloads the TTS model (it reloads on the next job). With `save=true` on the
reference endpoint, the recognized text is stored as that reference's
transcript — review it afterwards, STT still misses names/numbers. Supply
the known original transcript (`transcript` field, or
`align_to_saved_transcript` / `align_to_script` shortcuts) for **forced
alignment**: recognition then only provides timing, and the returned
words/timestamps are yours, verbatim.

## Emotion & delivery honesty

- **CustomVoice preset speakers** (and VoxCPM2's style prefix) receive a real
  natural-language instruction — inspect `effective_instruction` on the
  generation to see exactly what was sent.
- **Qwen Base cloning** has no instruction channel: `emotion`/`delivery` only
  select a reference recording tagged with the matching
  `emotion_tag`/`delivery_tag`, falling back to the voice's default reference.
  Tag variant takes (e.g. a whispered read) at upload time via
  `PATCH /api/references/{ref_id}`.

## Conventions

- IDs are 32-character hex strings; timestamps are ISO 8601 UTC.
- Closed vocabularies (`language`, `preset_speaker`) are canonicalised
  case-insensitively; unknown values fail with **400**.
- List endpoints accept `limit`/`offset` plus resource-specific filters
  (`q` free-text search where documented). Generations return
  `{items, total}`; voices/projects return plain arrays.
- Audio streams support HTTP `Range` requests (206) for `<audio>` seeking;
  add `?download=1` for an attachment download.
- Errors use `{"detail": "…"}` with **400** (validation/semantic),
  **404** (missing resource/file), **409** (conflict with active work),
  **413** (upload too large) and **500**/**503** (worker problems).
  Request-shape failures use FastAPI's **422** validation body instead.
  A generation can also *fail asynchronously*: poll until `status` is
  `done` or `error` even though polls return HTTP 200.

[Download the OpenAPI schema](/openapi.json) ·
[API guide (Markdown)](https://github.com/luchorocha/qwen3-tts-studio/blob/main/docs/API.md)
"""

TAGS = [
    {
        "name": "system",
        "description": "Discover what is installed and tuneable (`/api/options`), poll lightweight health/queue state, inspect host/worker diagnostics, and load models or set the default Base engine.",
    },
    {
        "name": "voices",
        "description": "Voice profiles and their reference recordings. Audio is uploaded as multipart form data and normalised server-side to mono 24 kHz WAV.",
    },
    {
        "name": "generations",
        "description": "Submit single-line speech jobs, poll or long-poll them, cancel queued work, stream/download WAV, regenerate takes and browse history.",
    },
    {
        "name": "projects",
        "description": "Multi-character dialogues: characters bound to cloned voices or preset speakers, ordered lines, batch generation, and combined WAV/ZIP exports.",
    },
    {
        "name": "transcription",
        "description": "Local speech-to-text (faster-whisper): transcribe uploads, stored voice references (optionally saving the transcript for cloning) and generated takes, with per-word timestamps.",
    },
]

_ERROR_DESCRIPTIONS = {
    400: "Bad request — validation or semantic error; `detail` explains what to fix.",
    404: "Not found — the resource (or its audio/file on disk) does not exist.",
    409: "Conflict — the operation clashes with active work (e.g. editing or deleting a job/line that is queued or generating, or switching models with a busy queue).",
    413: "Payload too large — uploaded audio exceeds 100 MB.",
    500: "Internal server error — the worker failed to complete the operation.",
    503: "Service unavailable — the inference worker is not running.",
}


def error_responses(*codes: int) -> dict:
    """Standard `{"detail": str}` error responses for route decorators."""
    return {code: {"model": ErrorResponse, "description": _ERROR_DESCRIPTIONS[code]} for code in codes}


def binary_responses(media_type: str) -> dict:
    return {
        200: {
            "description": (
                "Binary audio/file stream. Supports HTTP Range requests (206 "
                "Partial Content) for in-browser seeking; `?download=1` "
                "returns it as an attachment."
            ),
            "content": {media_type: {"schema": {"type": "string", "format": "binary"}}},
        },
        404: {"description": "Resource or file unavailable"},
    }
