#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
mkdir -p _site/audio _site/screenshots
cp site/screenshots/*.webp _site/screenshots/
cp site/index.html site/style.css site/player.js openapi.json _site/
cp docs/validation/audio/05_delivery_*.wav docs/validation/audio/dialogue/dialogue_combined.wav _site/audio/
python3 - <<'PY'
import array, json, wave
from pathlib import Path

peaks = {}
for path in Path("_site/audio").glob("*.wav"):
    with wave.open(str(path)) as audio:
        assert audio.getsampwidth() == 2
        samples = array.array("h", audio.readframes(audio.getnframes()))
    n = len(samples)
    bands = [max(map(abs, samples[i*n//80:(i+1)*n//80])) for i in range(80)]
    peaks[path.stem] = [round(100 * (v / max(bands)) ** .5) for v in bands]
Path("_site/peaks.json").write_text(json.dumps(peaks))
PY
