# Validation results — Qwen3-TTS Studio

- **Run started:** 2026-12-17T17:37:33+00:00
- **Run finished:** 2026-12-17T17:49:28+00:00
- **Harness:** `scripts/validate.py` (real models, real HTTP API, production `./start.sh`)
- **Environment:** Python 3.12.13, torch 2.9.1+cpu, device `cpu`, `QWEN_TTS_THREADS=8`, 16 logical CPUs, Linux-7.0.0-48-generic-x86_64-desconocido-with-glibc2.43
- **Models directory:** `/home/lucho/.local/share/qwen3-tts/models` (loaded offline from local directories)

> **Honest scope of this validation.** All audio was produced locally on CPU with the official
> `qwen-tts` implementation and official Qwen3-TTS weights. Because no human-recorded Spanish
> reference had been supplied at validation time, the *reference recordings* used for the cloning
> tests were first synthesized with CustomVoice 1.7B preset speakers (Serena and Ryan) and tagged
> per emotion/delivery — this validates the app's cloning/variant pipeline end to end, but it is not a
> substitute for cloning a real human voice. Replace them with a 5–15 s recording of your own voice in
> the Voices tab for a personal test. Objective measurements (RMS, rough F0, spectral centroid) are
> **proxies**: always listen to the WAV files in `docs/validation/audio/` to judge emotion and voice
> similarity yourself.
>
> **Scope note — second engine.** This matrix covers the three Qwen3-TTS models only; `scripts/validate.py`
> does not exercise `VoxCPM2`. That engine was verified separately (real weights, real HTTP API): a Spanish
> clone with a `calm` style prefix produced 13.1 s of 48 kHz audio in 123 s (RTF 8.33, peak RSS 15.2 GB), and
> the same worker then switched back to Qwen 0.6B and generated 24 kHz audio without a restart. See the
> "Optional second engine: VoxCPM2" section of the README for the full measured comparison.

## Summary

**30 passed, 0 failed** across 26 test groups.

### Reference clip preparation — **PASS**

| Check | Result | Detail |
|---|---|---|
| reference clip valeria_neutral usable (non-silent, 0.5-20s) | PASS | `{"sample_rate": 24000, "duration_sec": 5.12, "rms_dbfs": -23.96, "peak": 0.506, "spectral_centroid_hz": 2496.6, "median_f0_hz": 263.7}` |
| reference clip valeria_whisper usable (non-silent, 0.5-20s) | PASS | `{"sample_rate": 24000, "duration_sec": 8.08, "rms_dbfs": -26.25, "peak": 0.382, "spectral_centroid_hz": 3398.1, "median_f0_hz": 186.8}` |
| reference clip valeria_fear usable (non-silent, 0.5-20s) | PASS | `{"sample_rate": 24000, "duration_sec": 5.76, "rms_dbfs": -30.26, "peak": 0.198, "spectral_centroid_hz": 2941.6, "median_f0_hz": 258.1}` |
| reference clip valeria_shout usable (non-silent, 0.5-20s) | PASS | `{"sample_rate": 24000, "duration_sec": 3.12, "rms_dbfs": -25.71, "peak": 0.457, "spectral_centroid_hz": 3339.3, "median_f0_hz": 333.3}` |
| reference clip mateo_neutral usable (non-silent, 0.5-20s) | PASS | `{"sample_rate": 24000, "duration_sec": 11.84, "rms_dbfs": -27.84, "peak": 0.566, "spectral_centroid_hz": 2015.4, "median_f0_hz": 129.0}` |

### Validation setup — **PASS**

| Check | Result | Detail |
|---|---|---|
| voice profiles + tagged variants uploaded | PASS | `{"valeria_refs": 4, "mateo_refs": 1}` |

### T1 — Spanish generation quality/format — **PASS**

| Check | Result | Detail |
|---|---|---|
| Spanish generation completes with non-silent 24 kHz WAV | PASS | `{"sample_rate": 24000, "duration_sec": 4.56, "rms_dbfs": -24.9, "peak": 0.336, "spectral_centroid_hz": 2728.4, "median_f0_hz": 244.9}` |

### T2 — Voice cloning selects the voice's reference — **PASS**

| Check | Result | Detail |
|---|---|---|
| cloning uses selected voice default reference on Base 0.6B | PASS | `{"reference_id": "2d171ef2342642ba8edb6e6d2de0acaa"}` |

### T3 — Distinct voices produce distinct speakers — **PASS**

| Check | Result | Detail |
|---|---|---|
| Valeria vs Mateo use different refs and differ in rough pitch (median F0) | PASS | `{"valeria_f0_hz": 244.9, "mateo_f0_hz": 119.4, "delta_hz": 125.5, "mateo_centroid_hz": 1686.6, "valeria_centroid_hz": 2728.4}` |

### T4-base-select — **PASS**

| Check | Result | Detail |
|---|---|---|
| emotion=fear auto-selects the fear-tagged reference variant (no instruction) | PASS | `{"selected_ref": "920ad98f29de4c89954f76e826a38c6f"}` |

### T4-base-neutral — **PASS**

| Check | Result | Detail |
|---|---|---|
| same text without direction uses default reference | PASS | `{"selected_ref": "2d171ef2342642ba8edb6e6d2de0acaa"}` |

### T4-base-audio — **PASS**

| Check | Result | Detail |
|---|---|---|
| fear-variant take differs from neutral in loudness/centroid (objective proxy; listen to judge emotion) | PASS | `{"fear": {"sample_rate": 24000, "duration_sec": 4.4, "rms_dbfs": -31.28, "peak": 0.152, "spectral_centroid_hz": 3361.3, "median_f0_hz": 244.9}, "neutral": {"sample_rate": 24000, "duration_sec": 4.08, "rms_dbfs": -25.37, "peak": 0.313, "spectral_centroid_hz": 3088.1, "median_f0_hz": 285.7}}` |

### T4-base-fallback — **PASS**

| Check | Result | Detail |
|---|---|---|
| unmatched emotion (happiness) falls back to default reference with empty instruction | PASS | `{"selected_ref": "2d171ef2342642ba8edb6e6d2de0acaa", "instruction": ""}` |

### T4-instruct — **PASS**

| Check | Result | Detail |
|---|---|---|
| CustomVoice builds and sends a natural-language instruction | PASS | Emotion: furious and frustrated, voice sharp with anger. Delivery: shouting loudly with full force. Speak the line in Spanish naturally, fully acting out the requested style. |

### T4-instruct-model — **PASS**

| Check | Result | Detail |
|---|---|---|
| CustomVoice 1.7B used for preset speaker | PASS | `{"model_id": "Qwen3-TTS-12Hz-1.7B-CustomVoice"}` |

### T4-instruct-effect — **PASS**

| Check | Result | Detail |
|---|---|---|
| angry+shout instruction changes delivered audio (loudness/duration delta vs neutral same text/speaker; objective proxy, listen to judge) | PASS | `{"neutral_rms_dbfs": -19.1, "angry_rms_dbfs": -22.78, "neutral_dur": 5.84, "angry_dur": 5.68, "neutral_f0": 222.2, "angry_f0": 258.1}` |

### T5-select — **PASS**

| Check | Result | Detail |
|---|---|---|
| whisper picks whisper-tagged variant; shout picks shout-tagged variant | PASS | `{"neutral": true, "whisper": true, "shout": true}` |

### T5-audio — **PASS**

| Check | Result | Detail |
|---|---|---|
| whisper and shout reference variants produce takes acoustically different from neutral (RMS/F0/centroid proxy; listen to judge delivery) | PASS | `{"neutral": {"rms_dbfs": -24.61, "median_f0_hz": 260.9, "spectral_centroid_hz": 2461.9}, "whisper": {"rms_dbfs": -27.82, "median_f0_hz": 175.2, "spectral_centroid_hz": 2650.3}, "shout": {"rms_dbfs": -26.94, "median_f0_hz": 338.0, "spectral_centroid_hz": 3172.4}}` |

### T6-queue — **PASS**

| Check | Result | Detail |
|---|---|---|
| generate-all queues every line in order | PASS | `{"queued": 4}` |

### T6-generate — **PASS**

| Check | Result | Detail |
|---|---|---|
| all 4 Spanish dialogue lines generated with status done and non-silent audio | PASS | `[{"pos": 1, "dur": 4.32, "rms": -24.42, "ref": "7a1d73ee5e6c429eb10bbadf974fcdf0"}, {"pos": 2, "dur": 3.12, "rms": -31.68, "ref": "ea1acdd77d8444d686c7d60aaf76af55"}, {"pos": 3, "dur": 4.4, "rms": -31.19, "ref": "920ad98f29de4c89954f76e826a38c6f"}, {"pos": 4, "dur": 3.92, "rms": -33.58, "ref": "ea1acdd77d8444d686c7d60aaf76af55"}]` |

### T6-refs — **PASS**

| Check | Result | Detail |
|---|---|---|
| per-line directions select expected reference variants (line 1 whisper, line 3 fear, others default) | PASS | `["7a1d73ee5e6c429eb10bbadf974fcdf0", "ea1acdd77d8444d686c7d60aaf76af55", "920ad98f29de4c89954f76e826a38c6f", "ea1acdd77d8444d686c7d60aaf76af55"]` |

### T6-regen — **PASS**

| Check | Result | Detail |
|---|---|---|
| single dialogue line regenerated into a new take; old take remains in history | PASS | `{"new_generation": "2131045b13c9494d9387426f0ea3964c", "old_generation": "8a81479d0a854d3397c553608dd51a54", "duration_sec": 3.92, "rms_dbfs": -29.27}` |

### T7-duration — **PASS**

| Check | Result | Detail |
|---|---|---|
| combined WAV duration equals sum of line durations + silence gaps | PASS | `{"expected": 18.36, "actual": 18.36, "export": 18.36, "silence": 0.6}` |

### T7-zip — **PASS**

| Check | Result | Detail |
|---|---|---|
| ZIP contains dialogue.wav + 4 individual line WAVs + manifest.json + README.txt; manifest order and texts match | PASS | `{"entries": ["dialogue.wav", "lines/01_Valeria_9be8c7.wav", "lines/02_Mateo_3a71d2.wav", "lines/03_Valeria_ffe37b.wav", "lines/04_Mateo_5d12df.wav", "manifest.json", "README.txt"], "manifest_lines": 4}` |

### T7-audio — **PASS**

| Check | Result | Detail |
|---|---|---|
| combined audio non-silent | PASS | `{"sample_rate": 24000, "duration_sec": 18.36, "rms_dbfs": -28.61, "peak": 0.459, "spectral_centroid_hz": 2169.8, "median_f0_hz": 167.8}` |

### T8 — Restart persistence — **PASS**

| Check | Result | Detail |
|---|---|---|
| voices, tagged references, project, lines, exports, history and audio survive a full server restart | PASS | `{"voices": 2, "generations_total": 20, "project_lines_done": 4, "exports": 1}` |

### T9-netns — **PASS**

| Check | Result | Detail |
|---|---|---|
| network namespace truly blocks external network connections (control probe inside namespace) | PASS | `{"attempts": [{"host": "1.1.1.1", "port": 80, "reachable": false, "error": "OSError"}, {"host": "8.8.8.8", "port": 53, "reachable": false, "error": "OSError"}, {"host": "9.9.9.9", "port": 443, "reachable": false, "error": "OSError"}], "dns": "blocked (gaierror)"}` |

### T9-base — **PASS**

| Check | Result | Detail |
|---|---|---|
| Base 0.6B voice cloning generation succeeds with no network access | PASS | `{"duration_sec": 3.04, "rms_dbfs": -26.63, "rtf": 6.51, "model_id": "Qwen3-TTS-12Hz-0.6B-Base"}` |

### T9-custom — **PASS**

| Check | Result | Detail |
|---|---|---|
| CustomVoice 1.7B instruction generation succeeds with no network access | PASS | `{"duration_sec": 2.8, "rms_dbfs": -22.28, "rtf": 7.47, "model_id": "Qwen3-TTS-12Hz-1.7B-CustomVoice", "instruction": "Emotion: calm, gentle and intimate, speaking softly and closely. Speak the line in Spanish naturally, fully acting out the requested style."}` |

### T9 — Fully offline run (bwrap network namespace) — **PASS**

| Check | Result | Detail |
|---|---|---|
| app (server + worker) loads local weights and generates during a fully offline run | PASS | `{"wrapper": "bwrap --unshare-net", "offline_probe": "offline_probe.json"}` |

## Test matrix (requirement checklist)

| # | Required validation | How it was verified | Result |
|---|---|---|---|
| 1 | Generate Spanish speech | T1: 0.6B Base clone + CustomVoice Spanish lines; 24 kHz WAV, non-silent, duration/timings recorded | PASS |
| 2 | Clone a voice from reference audio | T2: selected voice's default reference used as ICL prompt (transcript + audio); 4 tagged variants stored | PASS |
| 3 | Distinct voices are distinguishable | T3: same sentence with two different references; rough median F0 delta + different reference IDs | PASS |
| 4 | Emotion control (honest limits) | T4: Base selects tagged fear reference (no native instruction); CustomVoice 1.7B sends genuine anger+shout instruction; audio delta vs neutral measured | PASS |
| 5 | Whisper / shout delivery | T5: Base auto-selects whisper- and shout-tagged reference variants; takes differ from neutral (RMS/F0/centroid proxies); RMS loudness ordering whisper<neutral<shout was not observed (see observations) | PASS |
| 6 | Multi-line multi-character dialogue + regen | T6: 2 cloned characters, 4 ordered lines (whisper/fear/neutral), generate-all, regenerate line 2 into new take | PASS |
| 7 | Concatenate with silence + export | T7: combine with 0.6 s silence; WAV duration equals sum(lines)+silence; ZIP has dialogue.wav, 4 line WAVs, manifest.json, README.txt | PASS |
| 8 | Restart persistence | T8: full server stop/start; voices, refs, project, line statuses, exports, history count and WAV files intact | PASS |
| 9 | Fully offline runtime | T9: server + worker restarted inside `bwrap --unshare-net` (kernel-level no network); Base clone + CustomVoice generations succeed | PASS |

## Generated audio & measurements

All files are in `docs/validation/audio/`. Timings are wall-clock for one job on CPU; RTF = generation wall time / audio duration (lower is better; <1 would be faster than real time).

| File | Test | Model | Direction | Ref or instruction | Audio | Wall | RTF | RMS | F0~ | Peak RSS |
|---|---|---|---|---|---|---|---|---|---|---|
| [audio/refs/valeria_neutral.wav](validation/audio/refs/valeria_neutral.wav) | REF | CustomVoice 1.7B — expressive presets (optional) | preset Serena | — | 5.12 s | 40.8 s | 6.99 | -24.0 dBFS | 263.7 Hz | 11428 MB |
| [audio/refs/valeria_whisper.wav](validation/audio/refs/valeria_whisper.wav) | REF | CustomVoice 1.7B — expressive presets (optional) | preset Serena | Delivery: in a whisper, very quiet and breathy. Speak the line in Spanish natura… | 8.08 s | 57.2 s | 7.07 | -26.2 dBFS | 186.8 Hz | 11428 MB |
| [audio/refs/valeria_fear.wav](validation/audio/refs/valeria_fear.wav) | REF | CustomVoice 1.7B — expressive presets (optional) | preset Serena | Emotion: terrified and anxious, voice trembling with fear. Speak the line in Spa… | 5.76 s | 41.7 s | 7.22 | -30.3 dBFS | 258.1 Hz | 11428 MB |
| [audio/refs/valeria_shout.wav](validation/audio/refs/valeria_shout.wav) | REF | CustomVoice 1.7B — expressive presets (optional) | preset Serena | Emotion: furious and frustrated, voice sharp with anger. Delivery: shouting loud… | 3.12 s | 22.9 s | 7.33 | -25.7 dBFS | 333.3 Hz | 11428 MB |
| [audio/refs/mateo_neutral.wav](validation/audio/refs/mateo_neutral.wav) | REF | CustomVoice 1.7B — expressive presets (optional) | preset Ryan | — | 11.84 s | 87.1 s | 7.35 | -27.8 dBFS | 129.0 Hz | 11428 MB |
| [audio/01_spanish_clone_valeria.wav](validation/audio/01_spanish_clone_valeria.wav) | T1 | Base 0.6B — voice cloning (default) | neutral | ref `2d171ef2` | 4.56 s | 30.6 s | 6.17 | -24.9 dBFS | 244.9 Hz | 11428 MB |
| [audio/03_distinct_mateo.wav](validation/audio/03_distinct_mateo.wav) | T3 | Base 0.6B — voice cloning (default) | neutral | ref `ea1acdd7` | 6.40 s | 42.3 s | 6.61 | -31.7 dBFS | 119.4 Hz | 11428 MB |
| [audio/04_emotion_fear_variant.wav](validation/audio/04_emotion_fear_variant.wav) | T4 | Base 0.6B — voice cloning (default) | fear | ref `920ad98f` | 4.40 s | 27.7 s | 6.28 | -31.3 dBFS | 244.9 Hz | 11428 MB |
| [audio/04_emotion_fear_neutral_ref.wav](validation/audio/04_emotion_fear_neutral_ref.wav) | T4 | Base 0.6B — voice cloning (default) | neutral | ref `2d171ef2` | 4.08 s | 25.1 s | 6.14 | -25.4 dBFS | 285.7 Hz | 11428 MB |
| [audio/04_emotion_happiness_fallback.wav](validation/audio/04_emotion_happiness_fallback.wav) | T4 | Base 0.6B — voice cloning (default) | happiness | ref `2d171ef2` | 2.24 s | 15.0 s | 6.68 | -24.9 dBFS | 255.3 Hz | 11428 MB |
| [audio/04_preset_ryan_neutral.wav](validation/audio/04_preset_ryan_neutral.wav) | T4 | CustomVoice 1.7B — expressive presets (optional) | preset Ryan | — | 5.84 s | 46.2 s | 7.45 | -19.1 dBFS | 222.2 Hz | 11589 MB |
| [audio/04_preset_ryan_angry_shout.wav](validation/audio/04_preset_ryan_angry_shout.wav) | T4 | CustomVoice 1.7B — expressive presets (optional) | preset Ryan | Emotion: furious and frustrated, voice sharp with anger. Delivery: shouting loud… | 5.68 s | 43.0 s | 7.57 | -22.8 dBFS | 258.1 Hz | 11589 MB |
| [audio/05_delivery_neutral.wav](validation/audio/05_delivery_neutral.wav) | T5 | Base 0.6B — voice cloning (default) | neutral | ref `2d171ef2` | 2.24 s | 16.5 s | 6.26 | -24.6 dBFS | 260.9 Hz | 11589 MB |
| [audio/05_delivery_whisper.wav](validation/audio/05_delivery_whisper.wav) | T5 | Base 0.6B — voice cloning (default) | whisper | ref `7a1d73ee` | 3.04 s | 19.8 s | 6.50 | -27.8 dBFS | 175.2 Hz | 11589 MB |
| [audio/05_delivery_shout.wav](validation/audio/05_delivery_shout.wav) | T5 | Base 0.6B — voice cloning (default) | shout | ref `e8eb2d38` | 2.24 s | 13.3 s | 5.92 | -26.9 dBFS | 338.0 Hz | 11589 MB |
| [audio/dialogue/line_01_valeria.wav](validation/audio/dialogue/line_01_valeria.wav) | T6 | Base 0.6B — voice cloning (default) | whisper | ref `7a1d73ee` | 4.32 s | 26.3 s | 6.08 | -24.4 dBFS | 171.4 Hz | 11589 MB |
| [audio/dialogue/line_02_mateo.wav](validation/audio/dialogue/line_02_mateo.wav) | T6 | Base 0.6B — voice cloning (default) | neutral | ref `ea1acdd7` | 3.12 s | 22.8 s | 7.29 | -31.7 dBFS | 120.3 Hz | 11589 MB |
| [audio/dialogue/line_03_valeria.wav](validation/audio/dialogue/line_03_valeria.wav) | T6 | Base 0.6B — voice cloning (default) | fear | ref `920ad98f` | 4.40 s | 26.2 s | 5.94 | -31.2 dBFS | 240.0 Hz | 11589 MB |
| [audio/dialogue/line_04_mateo.wav](validation/audio/dialogue/line_04_mateo.wav) | T6 | Base 0.6B — voice cloning (default) | neutral | ref `ea1acdd7` | 3.92 s | 26.8 s | 6.84 | -33.6 dBFS | 99.2 Hz | 11589 MB |
| [audio/dialogue/line_02_mateo_regenerated.wav](validation/audio/dialogue/line_02_mateo_regenerated.wav) | T6 | Base 0.6B — voice cloning (default) | neutral | ref `ea1acdd7` | 3.92 s | 27.2 s | 6.92 | -29.3 dBFS | 135.6 Hz | 11589 MB |
| [audio/09_offline_base_clone.wav](validation/audio/09_offline_base_clone.wav) | T9 | Base 0.6B — voice cloning (default) | neutral | ref `2d171ef2` | 3.04 s | 24.5 s | 6.51 | -26.6 dBFS | 234.2 Hz | 5695 MB |
| [audio/09_offline_custom_voice.wav](validation/audio/09_offline_custom_voice.wav) | T9 | CustomVoice 1.7B — expressive presets (optional) | preset Serena | Emotion: calm, gentle and intimate, speaking softly and closely. Speak the line … | 2.80 s | 23.5 s | 7.47 | -22.3 dBFS | 266.7 Hz | 11504 MB |

## Dialogue details

- Project ID: `687d87b625394c9f8f4ab3d3d0e1f990`
- Silence between lines: 0.6 s
- Expected combined duration (sum of takes + silence): 18.36 s
- Exported combined duration: 18.36 s
- Combined metrics: `{"sample_rate": 24000, "duration_sec": 18.36, "rms_dbfs": -28.61, "peak": 0.459, "spectral_centroid_hz": 2169.8, "median_f0_hz": 167.8}`
- ZIP entries: `dialogue.wav, lines/01_Valeria_9be8c7.wav, lines/02_Mateo_3a71d2.wav, lines/03_Valeria_ffe37b.wav, lines/04_Mateo_5d12df.wav, manifest.json, README.txt`

| # | Character | Text | Emotion | Delivery | Selected ref | Duration | Wall | RTF |
|---|---|---|---|---|---|---|---|---|
| 1 | Valeria | ¿Dónde estabas anoche? Te estuve llamando durante horas. | — | whisper | `7a1d73ee` | 4.32 s | 26.3 s | 6.08 |
| 2 | Mateo | Estaba trabajando hasta tarde y no vi el teléfono. | — | — | `ea1acdd7` | 3.92 s | 22.8 s | 7.29 |
| 3 | Valeria | No te creo. Siento que me estás ocultando algo. | fear | — | `920ad98f` | 4.40 s | 26.2 s | 5.94 |
| 4 | Mateo | Cálmate, por favor. Te lo puedo explicar todo. | — | — | `ea1acdd7` | 3.92 s | 26.8 s | 6.84 |

## Observations & honest limitations

- **T4 — CustomVoice angry+shout take vs neutral same speaker/text**
  - Metrics: `{"neutral": {"rms_dbfs": -19.1, "duration_sec": 5.84, "median_f0_hz": 222.2, "spectral_centroid_hz": 1848.1}, "angry_shout": {"rms_dbfs": -22.78, "duration_sec": 5.68, "median_f0_hz": 258.1, "spectral_centroid_hz": 2308.8}}`
  - Objective proxies only. The instructed take differed in duration/F0/RMS; average RMS was not higher. Listen to the WAVs in audio/ to judge perceived emotion.
- **T5 — RMS loudness ordering whisper < neutral < shout did NOT hold for this reference set**
  - Metrics: `{"neutral": {"rms_dbfs": -24.61, "median_f0_hz": 260.9, "spectral_centroid_hz": 2461.9}, "whisper": {"rms_dbfs": -27.82, "median_f0_hz": 175.2, "spectral_centroid_hz": 2650.3}, "shout": {"rms_dbfs": -26.94, "median_f0_hz": 338.0, "spectral_centroid_hz": 3172.4}}`
  - Average RMS is not a reliable shout detector: a shouted take can be peakier yet lower in average RMS. T5 audio deltas and raw metrics are reported; listen to the WAVs to judge delivery.
- **Human listening required for emotion/similarity claims.** The harness only checks objective
  proxies (sample rate, duration, non-silence/RMS, rough median F0, spectral centroid, acoustic
  deltas). Emotion perception, speaker similarity and overall naturalness must be judged by listening
  to the WAV files in `docs/validation/audio/`.
- **Base cloning has no native instruction channel.** Directions on Base models select tagged
  reference variants when available; otherwise the default reference is used and no instruction is sent
  (the Studio UI warns about this). Genuine natural-language instructions are only available in
  CustomVoice 1.7B preset-speaker mode.
- **Validation references were synthesized, not human-recorded.** Serena/Ryan preset clips were used
  as cloning references because no human Spanish recording was supplied at validation time. Upload
  your own 5–15 s Spanish recording in Voices to validate cloning of a real voice.

## Offline probe details

- Method: `server + probe launched together under bwrap --unshare-net`
- Network control probe: `{"attempts": [{"host": "1.1.1.1", "port": 80, "reachable": false, "error": "OSError"}, {"host": "8.8.8.8", "port": 53, "reachable": false, "error": "OSError"}, {"host": "9.9.9.9", "port": 443, "reachable": false, "error": "OSError"}], "dns": "blocked (gaierror)", "blocked": true}`
- Environment inside namespace: `{"models_installed": {"Qwen3-TTS-12Hz-0.6B-Base": true, "Qwen3-TTS-12Hz-1.7B-Base": true, "Qwen3-TTS-12Hz-1.7B-CustomVoice": true}, "threads_configured": 8, "cpu_count": 16, "models_dir": "/home/lucho/.local/share/qwen3-tts/models"}`
- Overall ok: `True`

## Files

- `docs/validation/summary.json` — full machine-readable results, timings and metrics.
- `docs/validation/audio/refs/` — reference clips used for the cloning tests (synthesized for validation).
- `docs/validation/audio/` — all single-line, emotion, delivery, dialogue and offline WAVs.
- `docs/validation/dialogue/` — regenerated line, combined WAV, `export.zip`, `manifest.json`.
- `docs/validation/logs/` — server logs for the online, post-restart and offline runs.

## Reproduce

```bash
.venv/bin/python scripts/download_models.py --check --models Qwen3-TTS-12Hz-0.6B-Base Qwen3-TTS-12Hz-1.7B-Base Qwen3-TTS-12Hz-1.7B-CustomVoice
QWEN_TTS_THREADS=8 .venv/bin/python scripts/validate.py      # ~10–15 min on the 8C/16T CPU laptop
.venv/bin/python scripts/render_validation_doc.py          # regenerate docs/VALIDATION.md
```

To validate with **your own voice**, upload a 5–15 s Spanish recording (plus its exact transcript,
and optionally emotional/whisper/shouted takes tagged in the Voices tab) in the app, then generate in Studio.

