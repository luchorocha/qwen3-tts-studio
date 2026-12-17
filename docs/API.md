# Qwen3-TTS Studio HTTP API

Start the application with `./start.sh`. The default origin is `http://127.0.0.1:8000`.
All application routes use the `/api` prefix. Returned audio and download URLs are relative to the origin.

| Resource | Purpose |
| --- | --- |
| [Swagger UI](http://127.0.0.1:8000/docs) | Try requests against your running studio. Changes affect your local data. |
| [ReDoc](http://127.0.0.1:8000/redoc) | Browse operations and request models. |
| [Live OpenAPI JSON](http://127.0.0.1:8000/openapi.json) | Import the running server's schema into a client. |
| [Repository OpenAPI JSON](../openapi.json) | Inspect the contract offline without starting the server. |

The interactive pages load browser assets from CDNs. The API and JSON schema work offline with installed models.

**Access** — The server has no authentication. Anyone who can reach it can read recordings,
run jobs and delete data. Keep the default loopback binding or put authentication and TLS in front of it.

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

A successful submission returns HTTP 201 and a job ID. Keep the ID to resume polling
after a disconnect. Submitting the same request again creates another job.
Use `GET /api/generations?limit=20&offset=0` for history (`items` and `total`).

## Voice options

- **Cloning** — Send `voice_id` and optionally `reference_id`. Add variants using
  `POST /api/voices/{voice_id}/references` with multipart fields `file`, `transcript`,
  `emotion_tag` and `delivery_tag`. Base models use tags to select recordings.
- **Preset speech** — Install the 1.7B CustomVoice model and choose a speaker from
  `GET /api/options`. Submit the following JSON to `POST /api/generations` and poll as above.

```json
{"preset_speaker":"Ryan","language":"English","text":"Welcome to the studio."}
```

## Dialogue workflow

Use JSON for each POST below. Replace placeholders with IDs returned by earlier calls.

| POST path | Example body |
| --- | --- |
| `/api/projects` | `{"title":"First scene"}` |
| `/api/projects/{project_id}/characters` | `{"name":"Ana","voice_id":"VOICE_ID"}` |
| `/api/projects/{project_id}/lines` | `{"character_id":"CHARACTER_ID","text":"Hola."}` |
| `/api/projects/{project_id}/generate` | `{"only_missing":true}` |
| `/api/projects/{project_id}/combine` | `{}` |

Before combining, poll `GET /api/projects/{project_id}` until every line is done.
Check `current_generation.error` for failed lines. The combine response includes
`audio_url` for the mixed WAV and `zip_url` for the archive with individual lines and manifest.

## Errors and schema updates

HTTP errors generally carry a JSON `detail` field. Check invalid settings (400),
missing resources or unavailable audio (404), conflicts with active work (409)
and request validation errors (422). A queued job can fail after submission.
Inspect its `status` and `error` even when polling returns HTTP 200.

After changing routes or models, run `.venv/bin/python scripts/export_openapi.py`
from the repository root. The backend tests compare the snapshot with the live schema.
