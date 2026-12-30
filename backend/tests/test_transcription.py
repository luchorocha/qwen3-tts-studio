"""STT endpoints against the fake worker engine (deterministic words)."""
from __future__ import annotations

import io

from test_api import create_voice, wait_generation


def test_transcribe_upload_words_and_timestamps(client, sample_audio):
    with open(sample_audio, "rb") as fh:
        r = client.post(
            "/api/transcribe",
            data={"language": "Spanish", "word_timestamps": "true"},
            files={"file": ("memo.wav", fh, "audio/wav")},
        )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["text"]
    assert body["language"] == "es"  # canonical code, not the app name
    assert body["model_id"] == "faster-whisper-small"
    assert body["source_type"] == "upload"
    assert body["duration_sec"] > 0.5
    assert body["segments"] and body["words"]
    starts = [w["start"] for w in body["words"]]
    ends = [w["end"] for w in body["words"]]
    assert starts == sorted(starts)
    assert all(e >= s for s, e in zip(starts, ends))
    assert all(w["end"] <= body["duration_sec"] + 0.01 for w in body["words"])
    # Flattened words are exactly the segments' words, in order.
    seg_words = [w for seg in body["segments"] for w in seg["words"]]
    assert [w["word"] for w in seg_words] == [w["word"] for w in body["words"]]

    # Without word timestamps: segments carry the text, words list is null.
    with open(sample_audio, "rb") as fh:
        r = client.post(
            "/api/transcribe",
            data={"word_timestamps": "false", "language": "en"},
            files={"file": ("memo.wav", fh, "audio/wav")},
        )
    assert r.status_code == 200, r.text
    assert r.json()["language"] == "en"
    assert r.json()["words"] is None
    assert r.json()["text"]


def test_transcribe_validation_errors(client, sample_audio):
    with open(sample_audio, "rb") as fh:
        r = client.post(
            "/api/transcribe",
            data={"language": "Klingon"},
            files={"file": ("memo.wav", fh, "audio/wav")},
        )
    assert r.status_code == 400 and "language" in r.json()["detail"].lower()

    with open(sample_audio, "rb") as fh:
        r = client.post(
            "/api/transcribe",
            data={"model_id": "faster-whisper-huge"},
            files={"file": ("memo.wav", fh, "audio/wav")},
        )
    assert r.status_code == 400

    r = client.post(
        "/api/transcribe",
        files={"file": ("junk.wav", io.BytesIO(b"not audio"), "audio/wav")},
    )
    assert r.status_code == 400


def test_options_advertise_stt_models(client):
    opts = client.get("/api/options").json()
    assert opts["default_stt_model"] == "faster-whisper-small"
    ids = {m["id"] for m in opts["stt_models"]}
    assert ids == {"faster-whisper-base", "faster-whisper-small", "faster-whisper-large-v3"}
    small = next(m for m in opts["stt_models"] if m["id"] == "faster-whisper-small")
    # Dummy checkpoints from conftest + fake engine => available in tests.
    assert small["installed"] is True and small["available"] is True
    assert small["download_command"].endswith("faster-whisper-small")
    langs = {l["code"]: l["name"] for l in opts["stt_languages"]}
    assert langs["es"] == "Spanish" and langs["en"] == "English"


def test_transcribe_reference_save_roundtrip(client, sample_audio):
    voice = create_voice(client, sample_audio, name="Transcribe Me")
    ref = voice["references"][0]
    assert ref["transcript"] == "hola que tal"

    # Default: recognize only, transcript untouched.
    r = client.post(f"/api/references/{ref['id']}/transcribe")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["source_type"] == "reference" and body["source_id"] == ref["id"]
    assert body["applied_to_reference"] is False
    current = client.get(f"/api/voices/{voice['id']}").json()["references"][0]
    assert current["transcript"] == "hola que tal"

    # save=true: recognized text becomes the reference transcript.
    r = client.post(f"/api/references/{ref['id']}/transcribe?save=true&language=Spanish")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["applied_to_reference"] is True
    assert body["language"] == "es"
    current = client.get(f"/api/voices/{voice['id']}").json()["references"][0]
    assert current["transcript"] == body["text"]

    assert client.post("/api/references/nope/transcribe").status_code == 404


def test_forced_alignment_unit():
    """The pure alignment mapper: supplied words inherit recognized spans,
    substitutions pair up, insertions interpolate, accents/punctuation and
    case do not break matching."""
    from worker.stt import align_words_to_transcript

    recognized = [{
        "start": 0.0, "end": 2.0, "text": "Hola mundo cruel",
        "words": [
            {"word": "Hola", "start": 0.0, "end": 0.4, "probability": 0.9},
            {"word": "mundo", "start": 0.5, "end": 1.0, "probability": 0.8},
            {"word": "cruel", "start": 1.1, "end": 2.0, "probability": 0.7},
        ],
    }]

    # Exact words (different case/punctuation/accents) map 1:1.
    segments, words = align_words_to_transcript("¡hola, MUNDO cruel!", recognized, 2.0, "es")
    assert [w["word"] for w in words] == ["¡hola,", "MUNDO", "cruel!"]
    assert [(w["start"], w["end"]) for w in words] == [(0.0, 0.4), (0.5, 1.0), (1.1, 2.0)]
    assert segments[0]["text"] == "¡hola, MUNDO cruel!"

    # One supplied word ASR missed (insertion) interpolates in the gap, and
    # a substituted word inherits its counterpart's span.
    segments, words = align_words_to_transcript("Hola hermoso mundo distinto", recognized, 2.0, "es")
    assert [w["word"] for w in words] == ["Hola", "hermoso", "mundo", "distinto"]
    assert (words[0]["start"], words[0]["end"]) == (0.0, 0.4)
    assert 0.4 <= words[1]["start"] < words[1]["end"] <= 0.5 + 1e-9 or words[1]["end"] <= words[2]["start"]
    assert (words[2]["start"], words[2]["end"]) == (0.5, 1.0)  # matched exactly
    assert (words[3]["start"], words[3]["end"]) == (1.1, 2.0)  # substitution pair
    starts = [w["start"] for w in words]
    assert starts == sorted(starts)
    assert all(w["end"] >= w["start"] for w in words)

    # Nothing recognized: supplied words spread over the whole duration.
    _segs, words = align_words_to_transcript("uno dos tres", [], 3.0, "es")
    assert [w["word"] for w in words] == ["uno", "dos", "tres"]
    assert words[0]["start"] == 0.0 and words[-1]["end"] == 3.0


def test_forced_alignment_api(client, sample_audio):
    provided = "La noche estaba tranquila y serena"
    with open(sample_audio, "rb") as fh:
        r = client.post(
            "/api/transcribe",
            data={"transcript": provided, "language": "Spanish"},
            files={"file": ("memo.wav", fh, "audio/wav")},
        )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["alignment_mode"] == "forced"
    assert body["provided_text"] == provided
    assert body["text"] == provided  # verbatim, not the ASR guess
    assert [w["word"] for w in body["words"]] == provided.split()
    assert all(w["end"] >= w["start"] for w in body["words"])

    # Free recognition stays the default when no transcript is supplied.
    with open(sample_audio, "rb") as fh:
        r = client.post("/api/transcribe", files={"file": ("memo.wav", fh, "audio/wav")})
    assert r.status_code == 200
    assert r.json()["alignment_mode"] == "recognition"
    assert r.json()["provided_text"] is None


def test_forced_alignment_reference_and_generation(client, sample_audio):
    voice = create_voice(client, sample_audio, name="Align Me")
    ref = voice["references"][0]  # transcript starts as "hola que tal"

    # Align to the saved transcript without changing it.
    r = client.post(f"/api/references/{ref['id']}/transcribe?align_to_saved_transcript=true")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["alignment_mode"] == "forced"
    assert body["provided_text"] == "hola que tal"
    assert [w["word"] for w in body["words"]] == ["hola", "que", "tal"]
    assert body["applied_to_reference"] is False

    # Explicit transcript overrides the saved one; save=true stores it.
    # (All params via `params=` — httpx would drop a URL query string.)
    r = client.post(
        f"/api/references/{ref['id']}/transcribe",
        params={"save": "true", "transcript": "hola forzado tal"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["provided_text"] == "hola forzado tal"
    current = client.get(f"/api/voices/{voice['id']}").json()["references"][0]
    assert current["transcript"] == "hola forzado tal"

    # Generation: align_to_script uses the requested text as supplied words.
    gen = client.post(
        "/api/generations",
        json={"preset_speaker": "Ryan", "text": "Align to this script please."},
    ).json()
    done = wait_generation(client, gen["id"])
    assert done["status"] == "done"
    r = client.post(f"/api/generations/{gen['id']}/transcribe?align_to_script=true&language=en")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["alignment_mode"] == "forced"
    assert body["text"] == "Align to this script please."
    assert [w["word"] for w in body["words"]] == ["Align", "to", "this", "script", "please."]


def test_transcribe_generation(client):
    gen = client.post(
        "/api/generations",
        json={"preset_speaker": "Ryan", "text": "Read this back to me."},
    ).json()
    done = wait_generation(client, gen["id"])
    assert done["status"] == "done"

    r = client.post(f"/api/generations/{gen['id']}/transcribe?language=en")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["source_type"] == "generation" and body["source_id"] == gen["id"]
    assert body["language"] == "en"
    assert body["text"]

    assert client.post("/api/generations/nope/transcribe").status_code == 404
