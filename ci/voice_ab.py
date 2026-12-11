#!/usr/bin/env python3
"""The voice A/B set for the owner: the sample brand's A/B script, read by today's Kokoro settings and by the new routes.

  python ci/voice_ab.py synth  --arms 1,2 --out raw       (one job per python environment: Kokoro / Chatterbox / Qwen3-TTS)
  python ci/voice_ab.py finish --raw raw --out ab [--status status.json]
        levels every read to the same loudness (the edit stage's own loudnorm, -16 LUFS), encodes 128 kbps mono MP3s,
        measures them (ci/voice_metrics.py), writes README.txt and the status JSON.

Arms (file names carry the labels; the audio has no spoken label):
  1 1-original-kokoro            today's path exactly: departments.voice.speakable(spoken_text(script)) -> Kokoro, voice bf_emma
                                 (the voice an earlier test video was cast with), speed 1.0, the same re-read loop for the read window
  2 2-kokoro-directed            Kokoro through the read director, livelier stock voice, expressive style
  3 3-chatterbox-neutral         Chatterbox through the read director, the authors' default exaggeration / cfg_weight
  4 4-chatterbox-expressive      the same with the "expressive or dramatic" settings from the model card
  5 5-qwen3tts-neutral           Qwen3-TTS 0.6B CustomVoice, director, the model's own sampling temperature
  6 6-qwen3tts-expressive        the same with freer sampling in the hook and the points
  7 7-chatterbox-turbo-neutral   Chatterbox-Turbo 350M (the faster sibling; a woman's built-in voice), director, temperature 0.8
  8 8-chatterbox-turbo-expressive  the same with freer sampling
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "engine"), str(ROOT), str(ROOT / "ci")]

BEATS = [
    {"beat": "hook", "line": "Not sure where to start with your skincare routine?"},
    {"beat": "situation", "line": "Most advice online is pretty generic. You want something that fits your own habits."},
    {"beat": "point", "line": "At Lumavale, you share your routine and upload a few photos. Within 14 days, you get a personalized guide. It covers more than 40 skin checkpoints."},
    {"beat": "point", "line": "Membership is yearly, and you can cancel anytime. You even get an updated guide each year."},
    {"beat": "cta", "line": "See how the guide works at lumavale.example"},
]
SCRIPT_TEXT = " ".join(b["line"] for b in BEATS)
SCRIPT = {"shots": BEATS, "body": SCRIPT_TEXT}
KIT = ROOT / "brands" / "sample-spec-test.json"
PRODUCT_NAME = "Lumavale Skin Studio Personal Guide (yearly membership)"       # the sample kit's product name
ORIGINAL_VOICE = "bf_emma"                                            # the voice an earlier test video was cast with
KOKORO_LIVELY = os.environ.get("HOOKYARD_AB_KOKORO_VOICE", "af_bella")

ARMS = {
    1: {"file": "1-original-kokoro", "model": "Kokoro-82M", "plugin": "kokoro", "style": "today's settings (no director)", "voice": ORIGINAL_VOICE,
        "listen": "The baseline the owner called monotone: one take of the whole script at an even pace, the same gap after every sentence, little pitch movement."},
    2: {"file": "2-kokoro-directed", "model": "Kokoro-82M + read director", "plugin": "kokoro_directed", "style": "expressive", "voice": KOKORO_LIVELY,
        "listen": "Same cheap model, livelier voice: faster, brighter hook, real pauses between beats, a slower clear call to action."},
    3: {"file": "3-chatterbox-neutral", "model": "Chatterbox 500M (Resemble AI)", "plugin": "chatterbox", "style": "neutral", "voice": "default",
        "listen": "A more human, less synthetic voice at the authors' default settings; check the pauses between beats and the ending 'lumavale dot example'."},
    4: {"file": "4-chatterbox-expressive", "model": "Chatterbox 500M (Resemble AI)", "plugin": "chatterbox", "style": "expressive", "voice": "default",
        "listen": "The same voice more animated (higher exaggeration, lower cfg): bigger rises on the hook; listen for words that sound rushed or odd."},
    5: {"file": "5-qwen3tts-neutral", "model": "Qwen3-TTS 0.6B CustomVoice (Alibaba Qwen)", "plugin": "qwen3tts", "style": "neutral",
        "voice": os.environ.get("HOOKYARD_AB_QWEN_VOICE", "vivian"), "listen": "A different voice family with natural-sounding rhythm; listen for slurred or swallowed words."},
    6: {"file": "6-qwen3tts-expressive", "model": "Qwen3-TTS 0.6B CustomVoice (Alibaba Qwen)", "plugin": "qwen3tts", "style": "expressive",
        "voice": os.environ.get("HOOKYARD_AB_QWEN_VOICE", "vivian"), "listen": "The same voice sampled more freely: livelier but less steady; listen for odd stress or glitches."},
    7: {"file": "7-chatterbox-turbo-neutral", "model": "Chatterbox-Turbo 350M (Resemble AI)", "plugin": "chatterbox_turbo", "style": "neutral", "voice": "default",
        "listen": "A woman's built-in voice from the faster Chatterbox sibling (the 500M model's own voice is a man's); check naturalness and the brand name."},
    8: {"file": "8-chatterbox-turbo-expressive", "model": "Chatterbox-Turbo 350M (Resemble AI)", "plugin": "chatterbox_turbo", "style": "expressive", "voice": "default",
        "listen": "The same voice sampled more freely (this model has no exaggeration control): livelier but check for glitches."},
}


def kit_pronunciations() -> dict:
    return json.loads(KIT.read_text()).get("pronunciations") or {}


def cpu_info() -> dict:
    model = ""
    try:
        model = next(l.split(":", 1)[1].strip() for l in open("/proc/cpuinfo") if l.startswith("model name"))
    except (OSError, StopIteration):
        pass
    return {"cpu": model, "nproc": os.cpu_count(), "machine": platform.machine(), "github_runner": bool(os.environ.get("GITHUB_ACTIONS"))}


def write_wav(path: Path, media) -> None:
    path.write_bytes(media.data)


def synth_original(plugin) -> tuple[object, dict]:
    """Exactly what voice.synthesize does today for a script with no pronunciations in its kit (the kit's pronunciations are not applied on today's path)."""
    from hookyard_engine.departments import voice as dept
    text = dept.speakable(dept.spoken_text({"shots": BEATS, "body": SCRIPT_TEXT}), PRODUCT_NAME, {})
    audio, speed = plugin.synthesize(text, ORIGINAL_VOICE), 1.0
    lo, hi = dept.READ_WINDOW_S
    for _ in range(2):
        if lo <= audio.duration_s <= hi:
            break
        target = lo + 1.0 if audio.duration_s < lo else hi - 1.0
        speed = round(min(max(speed * audio.duration_s / target, dept.SPEED_LIMITS[0]), dept.SPEED_LIMITS[1]), 3)
        audio = plugin.synthesize(text, ORIGINAL_VOICE, speed=speed)
    return audio, {"speed": speed, "text_given_to_model": text}


def cmd_synth(a) -> int:
    os.environ.setdefault("HOOKYARD_TTS_RELEASE", "1")      # free the model before whisper.cpp aligns the words (7 GB runner)
    from hookyard_engine.config import load_settings
    from hookyard_engine.registry import get_plugin
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    prons = kit_pronunciations()
    for n in [int(x) for x in a.arms.split(",")]:
        arm = ARMS[n]
        plugin = get_plugin("voice", arm["plugin"], settings=load_settings({}))
        t0 = time.monotonic()
        if n == 1:
            audio, extra = synth_original(plugin)
        else:
            audio = plugin.read_script(SCRIPT, arm["voice"], pronunciations=prons, product_name=PRODUCT_NAME, style=arm["style"])
            extra = {"pause_scale": audio.meta.get("pause_scale"), "timing_source": audio.meta.get("timing_source"),
                     "units": audio.meta.get("units"), "seed": audio.meta.get("seed"), "text_given_to_model": audio.meta.get("read_text")}
        wall = time.monotonic() - t0
        write_wav(out / f"{arm['file']}.raw.wav", audio)
        rec = {**{k: arm[k] for k in ("file", "model", "plugin", "style", "voice", "listen")}, "raw_duration_s": audio.duration_s,
               "synth_wall_s": round(wall, 1), "model_synth_s": audio.meta.get("synth_s"), **extra, **cpu_info()}
        (out / f"{arm['file']}.synth.json").write_text(json.dumps(rec, indent=1))
        print(f"arm {n} {arm['file']}: {audio.duration_s:.1f}s of speech in {wall:.1f}s wall", flush=True)
    return 0


def level_and_encode(raw: Path, mp3: Path, work: Path) -> dict:
    """Same treatment for every file: dead air at the ends set to 0.12 s / 0.35 s, loudnorm -16 LUFS (the edit stage's), 128 kbps mono MP3."""
    from hookyard_engine.media import audio as au
    from hookyard_engine.media.ffmpeg import probe
    work.mkdir(parents=True, exist_ok=True)
    sil = au.detect_silences(raw, min_dur=0.05)
    total = probe(raw).duration_s
    from hookyard_engine.media import timeline as tl
    kept = tl.trim_silences(sil, total, max_gap=10.0, keep_gap=10.0, lead=0.12, tail=0.35)
    trimmed = work / (raw.stem + ".trim.wav")
    au.trim_to_wav(raw, kept, trimmed)
    norm = work / (raw.stem + ".norm.wav")
    meas = au.normalise(trimmed, norm)
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-i", str(norm), "-ac", "1", "-codec:a", "libmp3lame", "-b:a", "128k", str(mp3)], check=True)
    return meas


def cmd_finish(a) -> int:
    import voice_metrics as vm
    raw_dir, out = Path(a.raw), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    work = Path(a.work)
    recs = []
    for jf in sorted(raw_dir.glob("*.synth.json")):
        rec = json.loads(jf.read_text())
        raw = raw_dir / f"{rec['file']}.raw.wav"
        mp3 = out / f"{rec['file']}.mp3"
        rec["input_loudness"] = level_and_encode(raw, mp3, work / "enc")
        rec["measures"] = vm.measure(mp3, SCRIPT_TEXT, work / "wer")
        rec["measures"].pop("file", None)
        rec["mp3_bytes"] = mp3.stat().st_size
        recs.append(rec)
        print(f"measured {mp3.name}", flush=True)
    if a.merge and Path(a.merge).exists():              # arms published by an earlier run stay in the numbers and the README
        have = {r["file"] for r in recs}
        recs += [r for r in json.loads(Path(a.merge).read_text()).get("arms", []) if r["file"] not in have]
    recs.sort(key=lambda r: r["file"])
    note = ""
    if a.holdback:
        names = ", ".join(r["file"] + ".mp3" for r in recs if r["file"][0] in a.holdback.replace(",", ""))
        note = (f"Not in this folder: {names} (the `samples` branch is limited to 40 MB and was full). It was measured and its numbers are in "
                "the summary below and in status/voice-ab.json; ask for it and it will be published after space is freed.\n")
    (out / "README.txt").write_text(readme(recs).replace("\nSUMMARY", "\n" + note + "\nSUMMARY", 1) if note else readme(recs))
    status = {"workflow": "voice-ab", "script": SCRIPT_TEXT, "caveat": vm.CAVEAT, "arms": recs, "pronunciations_used": kit_pronunciations(),
              "loudness": "every file: loudnorm to -16 LUFS, true peak -2.5 dBFS (hookyard_engine.media.audio.normalise), 128 kbps mono MP3",
              "runner": cpu_info(), "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    Path(a.status).write_text(json.dumps(status, indent=1))
    return 0


def readme(recs: list[dict]) -> str:
    lines = ["VOICE A/B SET - the sample brand's script (fictional Lumavale Skin Studio, never published)",
             "",
             'Script: "' + SCRIPT_TEXT + '"',
             "",
             "How to listen: play the files in order with the same volume. All were levelled to the same loudness (-16 LUFS), are 128 kbps mono",
             "MP3 and start with no spoken label. File 1 is exactly what today's path does. Tell us which number you prefer, and whether",
             "any word (the brand name 'Lumavale', the address 'lumavale dot example', the numbers) is read wrongly.",
             "The brand is read 'Loo-ma-vale' and the address 'Loo-ma-vale dot example', from the brand kit's pronunciations",
             "in files 2 to 8; file 1 has no pronunciation help, as today.",
             "Files 3, 4, 7 and 8 (Chatterbox) carry Resemble AI's inaudible PerTh watermark, which the model adds to everything it makes (kept on).",
             "Files 3 and 4 use the model's built-in voice, which sounds like a man; files 7 and 8 (Turbo) use a woman's built-in voice.",
             ""]
    for r in recs:
        m = r["measures"]
        w = m.get("whisper", {})
        lines += [r["file"] + ".mp3",
                  f"  model:      {r['model']}",
                  f"  voice:      {r['voice']}" + ("  (the model's own built-in voice)" if r["plugin"] == "chatterbox" else ""),
                  f"  settings:   {r['style']}" + (f"; pauses x{r['pause_scale']}" if r.get("pause_scale") not in (None, 1.0) else ""),
                  f"  synthesis:  {r['synth_wall_s']:.0f} s wall (model loading, all sentences, word timing) on {r['cpu'] or 'this machine'}, {r['nproc']} cores" + ("" if r.get("github_runner") else "  [not a GitHub runner]"),
                  f"  length:     {m['duration_s']:.1f} s, {m['speaking_rate']['wpm_overall']:.0f} words/min overall",
                  f"  whisper.cpp heard the end as: \"{w.get('heard_tail', 'n/a')}\"  (word error rate {w.get('wer_strict', 'n/a')}, {w.get('wer_adjusted', 'n/a')} counting brand, UK/US spelling and anytime as equal)",
                  f"  listen for: {next((a['listen'] for a in ARMS.values() if a['file'] == r['file']), r['listen'])}", ""]
    lines += ["SUMMARY (measured on the MP3s; pitch from Praat; 'spread' = standard deviation of pitch in semitones, higher = more movement)",
              "file                          secs  words/min  pitch Hz  spread  range(5-95%)  pauses>0.4s  word errors (strict/adjusted)  synthesis s"]
    for r in recs:
        m, w = r["measures"], r["measures"].get("whisper", {})
        lines.append(f"{r['file']:<29} {m['duration_s']:>5.1f} {m['speaking_rate']['wpm_overall']:>10.0f} {m['pitch']['median_hz']:>9.0f} "
                     f"{m['pitch']['sd_semitones']:>7.2f} {m['pitch']['range_semitones_p5_p95']:>12.1f} {m['pauses']['count_over_0_4s']:>12} "
                     f"{str(w.get('wer_strict', 'n/a')):>14} /{str(w.get('wer_adjusted', 'n/a')):<14} {r['synth_wall_s']:>10.0f}")
    lines += ["", "Numbers for every file (pitch, loudness movement, pauses, word error rate) are in status/voice-ab.json on the ci-status branch.",
              "Caution: " + __import__("voice_metrics").CAVEAT]
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("synth")
    s.add_argument("--arms", required=True)
    s.add_argument("--out", required=True)
    f = sub.add_parser("finish")
    f.add_argument("--raw", required=True)
    f.add_argument("--out", required=True)
    f.add_argument("--work", default="/tmp/hk-ab-work")
    f.add_argument("--status", default="voice-ab.json")
    f.add_argument("--holdback", default="", help="arm numbers whose MP3 is not published (named in the README)")
    f.add_argument("--merge", default="", help="status JSON of an earlier run whose other arms are kept")
    a = ap.parse_args(argv)
    return {"synth": cmd_synth, "finish": cmd_finish}[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())
