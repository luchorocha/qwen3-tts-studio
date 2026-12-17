#!/usr/bin/env python3
"""Render docs/VALIDATION.md from a scripts/validate.py summary.json.

Usage:
    .venv/bin/python scripts/render_validation_doc.py \
        --summary docs/validation/summary.json \
        --out docs/VALIDATION.md
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def fmt_ms(ms) -> str:
    if ms is None:
        return "—"
    return f"{ms / 1000:.1f} s"


def fmt_num(v, digits=2, suffix="") -> str:
    if v is None:
        return "—"
    try:
        return f"{float(v):.{digits}f}{suffix}"
    except (TypeError, ValueError):
        return str(v)


TEST_NAMES = {
    "REF": "Reference clip preparation",
    "SETUP": "Validation setup",
    "T1": "Spanish generation quality/format",
    "T2": "Voice cloning selects the voice's reference",
    "T3": "Distinct voices produce distinct speakers",
    "T4": "Emotion direction: Base tagged variant + CustomVoice instruction",
    "T5": "Whisper / shout: Base tagged reference variants",
    "T6": "Multi-line dialogue + per-line regeneration",
    "T7": "Concat with silence + ZIP export",
    "T8": "Restart persistence",
    "T9": "Fully offline run (bwrap network namespace)",
    "FATAL": "Harness execution",
}


def render(summary: dict) -> str:
    env = summary.get("environment", {})
    gens = summary.get("generations", {})
    checks = summary.get("results", []) or []
    # The harness writes checks only to stdout; derive pass/fail from summary if present.
    # Newer harness runs also store checks in summary["checks"].
    checks = summary.get("checks", []) or checks
    passed = [c for c in checks if c.get("passed")]
    failed = [c for c in checks if not c.get("passed")]

    lines: list[str] = []
    lines.append("# Validation results — Qwen3-TTS Studio")
    lines.append("")
    lines.append(f"- **Run started:** {summary.get('started_at', '—')}")
    lines.append(f"- **Run finished:** {summary.get('finished_at', '—')}")
    lines.append(f"- **Harness:** `{summary.get('harness', 'scripts/validate.py')}` (real models, real HTTP API, production `./start.sh`)")
    lines.append(
        f"- **Environment:** Python {env.get('python', '—')}, torch {env.get('torch', '—')}, "
        f"device `{env.get('device_configured', 'cpu')}`, `QWEN_TTS_THREADS={env.get('threads_env_override') or env.get('threads_configured')}`, "
        f"{env.get('cpu_count')} logical CPUs, {env.get('platform', '—')}"
    )
    lines.append(f"- **Models directory:** `{env.get('models_dir', '—')}` (loaded offline from local directories)")
    lines.append("")
    lines.append("> **Honest scope of this validation.** All audio was produced locally on CPU with the official")
    lines.append("> `qwen-tts` implementation and official Qwen3-TTS weights. Because no human-recorded Spanish")
    lines.append("> reference had been supplied at validation time, the *reference recordings* used for the cloning")
    lines.append("> tests were first synthesized with CustomVoice 1.7B preset speakers (Serena and Ryan) and tagged")
    lines.append("> per emotion/delivery — this validates the app's cloning/variant pipeline end to end, but it is not a")
    lines.append("> substitute for cloning a real human voice. Replace them with a 5–15 s recording of your own voice in")
    lines.append("> the Voices tab for a personal test. Objective measurements (RMS, rough F0, spectral centroid) are")
    lines.append("> **proxies**: always listen to the WAV files in `docs/validation/audio/` to judge emotion and voice")
    lines.append("> similarity yourself.")
    lines.append("")

    lines.append("## Summary")
    lines.append("")
    if checks:
        lines.append(f"**{len(passed)} passed, {len(failed)} failed** across {len({c.get('test') for c in checks})} test groups.")
    else:
        lines.append("Per-check results are listed in `summary.json`; see the matrix below.")
    lines.append("")
    # Group checks by test id, preserving order.
    by_test: dict[str, list[dict]] = {}
    for c in checks:
        by_test.setdefault(str(c.get("test")), []).append(c)
    for tid, items in by_test.items():
        status = "PASS" if all(i.get("passed") for i in items) else "FAIL"
        label = TEST_NAMES.get(tid)
        prefix = f"{tid} — {label}" if label and tid not in ("REF", "SETUP") else (label or tid)
        lines.append(f"### {prefix} — **{status}**")
        lines.append("")
        lines.append("| Check | Result | Detail |")
        lines.append("|---|---|---|")
        for c in items:
            detail = c.get("detail")
            if isinstance(detail, (dict, list)):
                detail_s = "`" + json.dumps(detail, ensure_ascii=False) + "`"
            else:
                detail_s = str(detail) if detail is not None else ""
            detail_s = detail_s.replace("|", "\\|")
            if len(detail_s) > 500:
                detail_s = detail_s[:500] + "…"
            lines.append(f"| {c.get('name', '')} | {'PASS' if c.get('passed') else 'FAIL'} | {detail_s} |")
        lines.append("")

    lines.append("## Test matrix (requirement checklist)")
    lines.append("")
    lines.append("| # | Required validation | How it was verified | Result |")
    lines.append("|---|---|---|---|")

    def group_ok(*tids: str) -> str:
        items = [
            c for c in checks
            if any(str(c.get("test")) == tid or str(c.get("test")).startswith(tid + "-") for tid in tids)
        ]
        if not items:
            return "not run"
        return "PASS" if all(i.get("passed") for i in items) else "**FAIL**"

    rows = [
        ("1", "Generate Spanish speech", "T1: 0.6B Base clone + CustomVoice Spanish lines; 24 kHz WAV, non-silent, duration/timings recorded", group_ok("T1")),
        ("2", "Clone a voice from reference audio", "T2: selected voice's default reference used as ICL prompt (transcript + audio); 4 tagged variants stored", group_ok("T2", "SETUP")),
        ("3", "Distinct voices are distinguishable", "T3: same sentence with two different references; rough median F0 delta + different reference IDs", group_ok("T3")),
        ("4", "Emotion control (honest limits)", "T4: Base selects tagged fear reference (no native instruction); CustomVoice 1.7B sends genuine anger+shout instruction; audio delta vs neutral measured", group_ok("T4")),
        ("5", "Whisper / shout delivery", "T5: Base auto-selects whisper- and shout-tagged reference variants; takes differ from neutral (RMS/F0/centroid proxies); RMS loudness ordering whisper<neutral<shout was not observed (see observations)", group_ok("T5")),
        ("6", "Multi-line multi-character dialogue + regen", "T6: 2 cloned characters, 4 ordered lines (whisper/fear/neutral), generate-all, regenerate line 2 into new take", group_ok("T6")),
        ("7", "Concatenate with silence + export", "T7: combine with 0.6 s silence; WAV duration equals sum(lines)+silence; ZIP has dialogue.wav, 4 line WAVs, manifest.json, README.txt", group_ok("T7")),
        ("8", "Restart persistence", "T8: full server stop/start; voices, refs, project, line statuses, exports, history count and WAV files intact", group_ok("T8")),
        ("9", "Fully offline runtime", "T9: server + worker restarted inside `bwrap --unshare-net` (kernel-level no network); Base clone + CustomVoice generations succeed", group_ok("T9")),
    ]
    for row in rows:
        lines.append("| " + " | ".join(row) + " |")
    lines.append("")

    lines.append("## Generated audio & measurements")
    lines.append("")
    lines.append("All files are in `docs/validation/audio/`. Timings are wall-clock for one job on CPU; RTF = generation wall time / audio duration (lower is better; <1 would be faster than real time).")
    lines.append("")
    lines.append("| File | Test | Model | Direction | Ref or instruction | Audio | Wall | RTF | RMS | F0~ | Peak RSS |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|---|")
    for name, rec in gens.items():
        m = rec.get("metrics", {})
        model = rec.get("model_label") or rec.get("model_id") or "—"
        if rec.get("preset_speaker"):
            direction = f"preset {rec.get('preset_speaker')}"
            instr = (rec.get("effective_instruction") or "—").replace("|", "\\|")
            if len(instr) > 80:
                instr = instr[:80] + "…"
            ref_or_instr = instr
        else:
            direction = " / ".join(x for x in [rec.get("emotion"), rec.get("delivery")] if x) or "neutral"
            ref_id = rec.get("reference_id") or "current line take"
            ref_or_instr = f"ref `{str(ref_id)[:8]}`"
        audio = rec.get("audio_file", "")
        lines.append(
            "| "
            + " | ".join(
                [
                    f"[{audio}](validation/{audio})" if audio else name,
                    str(rec.get("test", "")),
                    str(model),
                    direction,
                    ref_or_instr,
                    fmt_num(rec.get("duration_sec"), 2, " s"),
                    fmt_ms(rec.get("total_ms")),
                    fmt_num(rec.get("rtf"), 2),
                    fmt_num(m.get("rms_dbfs"), 1, " dBFS"),
                    fmt_num(m.get("median_f0_hz"), 1, " Hz"),
                    fmt_num(rec.get("peak_rss_mb"), 0, " MB"),
                ]
            )
            + " |"
        )
    lines.append("")

    dlg = summary.get("dialogue")
    if dlg:
        lines.append("## Dialogue details")
        lines.append("")
        lines.append(f"- Project ID: `{dlg.get('project_id')}`")
        lines.append(f"- Silence between lines: {dlg.get('silence_sec')} s")
        lines.append(f"- Expected combined duration (sum of takes + silence): {dlg.get('expected_duration_sec')} s")
        lines.append(f"- Exported combined duration: {dlg.get('export_duration_sec')} s")
        lines.append(f"- Combined metrics: `{json.dumps(dlg.get('combined_metrics', {}), ensure_ascii=False)}`")
        lines.append(f"- ZIP entries: `{', '.join(dlg.get('zip_entries', []))}`")
        lines.append("")
        lines.append("| # | Character | Text | Emotion | Delivery | Selected ref | Duration | Wall | RTF |")
        lines.append("|---|---|---|---|---|---|---|---|---|")
        for item in dlg.get("lines", []):
            ref_id = str(item.get("reference_id") or "")[:8]
            text = str(item.get("text", "")).replace("|", "\\|")
            who = item.get("character") or str(item.get("line_id", ""))[:8]
            lines.append(
                f"| {item.get('position')} | {who} | {text} | {item.get('emotion') or '—'} | "
                f"{item.get('delivery') or '—'} | `{ref_id}` | {fmt_num(item.get('duration_sec'), 2, ' s')} | "
                f"{fmt_ms(item.get('total_ms'))} | {fmt_num(item.get('rtf'), 2)} |"
            )
        lines.append("")

    obs = summary.get("observations") or []
    offline = summary.get("offline") or {}
    lines.append("## Observations & honest limitations")
    lines.append("")
    for o in obs:
        lines.append(f"- **{o.get('test', '')} — {o.get('finding', '')}**")
        if o.get("metrics"):
            lines.append(f"  - Metrics: `{json.dumps(o['metrics'], ensure_ascii=False)}`")
        if o.get("note"):
            lines.append(f"  - {o['note']}")
    lines.append("- **Human listening required for emotion/similarity claims.** The harness only checks objective")
    lines.append("  proxies (sample rate, duration, non-silence/RMS, rough median F0, spectral centroid, acoustic")
    lines.append("  deltas). Emotion perception, speaker similarity and overall naturalness must be judged by listening")
    lines.append("  to the WAV files in `docs/validation/audio/`.")
    lines.append("- **Base cloning has no native instruction channel.** Directions on Base models select tagged")
    lines.append("  reference variants when available; otherwise the default reference is used and no instruction is sent")
    lines.append("  (the Studio UI warns about this). Genuine natural-language instructions are only available in")
    lines.append("  CustomVoice 1.7B preset-speaker mode.")
    lines.append("- **Validation references were synthesized, not human-recorded.** Serena/Ryan preset clips were used")
    lines.append("  as cloning references because no human Spanish recording was supplied at validation time. Upload")
    lines.append("  your own 5–15 s Spanish recording in Voices to validate cloning of a real voice.")
    lines.append("")
    if offline:
        lines.append("## Offline probe details")
        lines.append("")
        lines.append(f"- Method: `{offline.get('offline_probe_note', 'server + probe launched together under bwrap --unshare-net')}`")
        lines.append(f"- Network control probe: `{json.dumps(offline.get('network_probe', {}), ensure_ascii=False)}`")
        lines.append(f"- Environment inside namespace: `{json.dumps(offline.get('environment', {}), ensure_ascii=False)}`")
        lines.append(f"- Overall ok: `{offline.get('ok')}`")
        lines.append("")

    lines.append("## Files")
    lines.append("")
    lines.append("- `docs/validation/summary.json` — full machine-readable results, timings and metrics.")
    lines.append("- `docs/validation/audio/refs/` — reference clips used for the cloning tests (synthesized for validation).")
    lines.append("- `docs/validation/audio/` — all single-line, emotion, delivery, dialogue and offline WAVs.")
    lines.append("- `docs/validation/dialogue/` — regenerated line, combined WAV, `export.zip`, `manifest.json`.")
    lines.append("- `docs/validation/logs/` — server logs for the online, post-restart and offline runs.")
    lines.append("")
    lines.append("## Reproduce")
    lines.append("")
    lines.append("```bash")
    lines.append(".venv/bin/python scripts/download_models.py --check --models Qwen3-TTS-12Hz-0.6B-Base Qwen3-TTS-12Hz-1.7B-Base Qwen3-TTS-12Hz-1.7B-CustomVoice")
    lines.append("QWEN_TTS_THREADS=8 .venv/bin/python scripts/validate.py      # ~10–15 min on the 8C/16T CPU laptop")
    lines.append(".venv/bin/python scripts/render_validation_doc.py          # regenerate docs/VALIDATION.md")
    lines.append("```")
    lines.append("")
    lines.append("To validate with **your own voice**, upload a 5–15 s Spanish recording (plus its exact transcript,")
    lines.append("and optionally emotional/whisper/shouted takes tagged in the Voices tab) in the app, then generate in Studio.")
    lines.append("")
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--summary", default="docs/validation/summary.json")
    parser.add_argument("--out", default="docs/VALIDATION.md")
    args = parser.parse_args()
    summary_path = Path(args.summary)
    data = json.loads(summary_path.read_text(encoding="utf-8"))
    out_text = render(data)
    Path(args.out).write_text(out_text, encoding="utf-8")
    print(f"Wrote {args.out} ({len(out_text)} bytes) from {summary_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
