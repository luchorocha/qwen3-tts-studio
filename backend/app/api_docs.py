"""Public OpenAPI metadata shared by the API routes."""

DESCRIPTION = """
Run the studio locally and use the same origin for every request. No API key is
required. Anyone with access can read recordings, submit work and delete data.
Keep the server on loopback unless you provide access controls.

1. Check `GET /api/options` for installed models, languages and speakers.
2. Upload a voice with `POST /api/voices` (multipart form fields `name`, `file`
   and optionally `transcript`), or use an installed CustomVoice speaker.
3. Submit JSON to `POST /api/generations` with `text` and either `voice_id` or
   `preset_speaker`. A **201** response means the job was queued.
4. Poll `GET /api/generations/{gen_id}` with the returned `id`. On `done`,
   fetch `audio_url` for WAV audio. On `error`, inspect the `error` field.

[Download the OpenAPI schema](/openapi.json)
"""

TAGS = [
    {"name": "system", "description": "Inspect health, available settings, models and worker diagnostics."},
    {"name": "voices", "description": "Manage voice profiles and their reference recordings. Upload audio as multipart form data."},
    {"name": "generations", "description": "Queue speech, poll jobs, retrieve WAV files and manage history."},
    {"name": "projects", "description": "Create dialogues, assign characters, generate lines and export WAV or ZIP files."},
]


def binary_responses(media_type: str) -> dict:
    return {
        200: {"content": {media_type: {"schema": {"type": "string", "format": "binary"}}}},
        404: {"description": "Resource or file unavailable"},
    }
