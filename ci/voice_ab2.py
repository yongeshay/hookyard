#!/usr/bin/env python3
"""Voice A/B round three: American women's voices only, the sample brand's script (ci/voice_ab.py).

  python ci/voice_ab2.py synth  --arms C,D,E --out raw        (Gemini arms A,B need GEMINI_API_KEY: at most --max-requests requests in total)
  python ci/voice_ab2.py finish --raw raw --out ab [--status voice-ab3.json] [--mos]
        levels every read to -16 LUFS (the edit stage's loudnorm), 128 kbps mono MP3, measures (ci/voice_metrics.py: round-one
        measures + join discontinuity + optional MOS proxy), writes README.txt and the status JSON.

Arms (no spoken labels in the audio):
  A  gemini-<voice>              Gemini TTS, free tier, ONE request for the whole script, voice HOOKYARD_AB_GEMINI_A (default Sulafat)
  B  gemini-<voice>              the same with a second voice, HOOKYARD_AB_GEMINI_B (default Aoede), only if quota allows
  C  chatterbox-female-calm      Chatterbox 500M on a synthetic reference (Kokoro af_heart, 9 s), exaggeration 0.5, cfg 0.4
  D  chatterbox-female-lively    the same, exaggeration 0.7, cfg 0.3
  E  kokoro-american             Kokoro-82M af_heart (VOICES.md overall grade A), read director, style natural
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "engine"), str(ROOT), str(ROOT / "ci")]

import voice_ab as ab  # noqa: E402  (round one: script, level_and_encode, cpu_info)

GEM_A = os.environ.get("HOOKYARD_AB_GEMINI_A", "Sulafat")
GEM_B = os.environ.get("HOOKYARD_AB_GEMINI_B", "Aoede")
ARMS = {
    "A": {"file": f"A-gemini-{GEM_A.lower()}", "model": "Gemini TTS (Google, free tier)", "plugin": "gemini_tts", "style": "style note: warm, upbeat American woman in her late twenties talking to camera", "voice": GEM_A,
          "listen": "A synthetic prebuilt voice steered by a written style note: check whether it sounds conversational rather than like an announcer, and whether pauses and the brand name 'Lumavale' are right."},
    "B": {"file": f"B-gemini-{GEM_B.lower()}", "model": "Gemini TTS (Google, free tier)", "plugin": "gemini_tts", "style": "same style note as A", "voice": GEM_B,
          "listen": "The same request with a second prebuilt voice: compare warmth and pacing with A."},
    "C": {"file": "C-chatterbox-female-calm", "model": "Chatterbox 500M (Resemble AI) on a synthetic Kokoro reference voice", "plugin": "chatterbox_female", "style": "calm (exaggeration 0.5, cfg_weight 0.4, temperature 0.75)", "voice": "reference clip made from Kokoro af_heart",
          "listen": "The model with the most pitch movement in round one, now in a woman's timbre: listen for a steady, unhurried read and whether the voice stays the same woman in every sentence."},
    "D": {"file": "D-chatterbox-female-lively", "model": "Chatterbox 500M (Resemble AI) on a synthetic Kokoro reference voice", "plugin": "chatterbox_female", "style": "lively (exaggeration 0.7, cfg_weight 0.3, temperature 0.8)", "voice": "reference clip made from Kokoro af_heart",
          "listen": "The same voice more animated: bigger rises on the hook; listen for rushed words, odd stress or a change of voice between sentences."},
    "E": {"file": "E-kokoro-american", "model": "Kokoro-82M + read director", "plugin": "kokoro_directed", "style": "natural (speed 1.0 everywhere, beats read as one text, no stress mark)", "voice": "af_heart",
          "listen": "The cheap local baseline in the model card's top-graded American woman's voice at an even pace; round one's bf_emma was British: check whether the 'silly accent' is gone and whether the joins between beats are smooth."},
}
CB_SETTINGS = {"C": "calm", "D": "lively"}


def cmd_synth(a) -> int:
    os.environ.setdefault("HOOKYARD_TTS_RELEASE", "1")
    os.environ["HOOKYARD_GEMINI_TTS_MAX_REQUESTS"] = str(a.max_requests)
    os.environ.setdefault("HOOKYARD_GEMINI_TTS_FALLBACK", "none")      # the A/B must never publish a local voice under a Gemini name
    from hookyard_engine.config import load_settings
    from hookyard_engine.registry import get_plugin
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    prons = ab.kit_pronunciations()
    for n in a.arms.split(","):
        arm = ARMS[n]
        plugin = get_plugin("voice", arm["plugin"], settings=load_settings({}))
        style = {"A": "natural", "B": "natural", "E": "natural"}.get(n) or CB_SETTINGS[n]
        voice = arm["voice"] if arm["plugin"] != "chatterbox_female" else "kokoro-ref"
        t0 = time.monotonic()
        try:
            audio = plugin.read_script(ab.SCRIPT, "af_heart" if n == "E" else voice, pronunciations=prons, product_name=ab.PRODUCT_NAME, style=style)
        except Exception as exc:  # noqa: BLE001  one failed arm must not stop the others
            (out / f"{arm['file']}.error.json").write_text(json.dumps({"file": arm["file"], "error": f"{type(exc).__name__}: {str(exc)[:300]}"}))
            print(f"arm {n} {arm['file']} FAILED: {type(exc).__name__}: {str(exc)[:200]}", flush=True)
            continue
        wall = time.monotonic() - t0
        (out / f"{arm['file']}.raw.wav").write_bytes(audio.data)
        meta = audio.meta
        rec = {**{k: arm[k] for k in ("file", "model", "plugin", "style", "voice", "listen")}, "raw_duration_s": audio.duration_s, "synth_wall_s": round(wall, 1),
               "model_synth_s": meta.get("synth_s"), "timing_source": meta.get("timing_source"), "seed": meta.get("seed"), "text_given_to_model": meta.get("read_text"),
               "units": meta.get("units"), "pause_scale": meta.get("pause_scale"), "tempo": meta.get("tempo"), **ab.cpu_info()}
        if arm["plugin"] == "gemini_tts":
            rec["gemini"] = {k: meta.get(k) for k in ("model", "api_shape", "cache_hit", "requests_used", "request_log", "usage", "pauses_s", "fallback", "style_note")}
        (out / f"{arm['file']}.synth.json").write_text(json.dumps(rec, indent=1))
        print(f"arm {n} {arm['file']}: {audio.duration_s:.1f}s of speech in {wall:.1f}s wall", flush=True)
    return 0


def gemini_cost(rec: dict, duration_s: float) -> dict:
    """Free tier: $0. Paid equivalent from the price list in docs/MODELS.md (gemini-3.8-flash-tts: $0.50 per 1M input tokens, $9.00 per
    1M audio output tokens). Audio output is counted at 25 tokens per second of audio (Google's published audio rate); the real
    count from the response's usage metadata is used when the API gave one."""
    g = rec.get("gemini") or {}
    usage = g.get("usage") or {}
    out_tok = usage.get("candidatesTokenCount") or usage.get("output_tokens") or usage.get("total_output_tokens")
    estimated = out_tok is None
    out_tok = out_tok or int(round(duration_s * 25))
    in_tok = usage.get("promptTokenCount") or usage.get("input_tokens") or usage.get("total_input_tokens") or 150
    usd = in_tok * 0.50 / 1e6 + out_tok * 9.00 / 1e6
    return {"free_tier_usd": 0.0, "paid_equivalent_usd": round(usd, 4), "output_tokens": out_tok, "input_tokens": in_tok, "tokens_estimated": estimated or "input"}


def cmd_finish(a) -> int:
    import voice_metrics as vm
    raw_dir, out = Path(a.raw), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    work = Path(a.work)
    recs = []
    for jf in sorted(raw_dir.glob("*.synth.json")):
        rec = json.loads(jf.read_text())
        mp3 = out / f"{rec['file']}.mp3"
        rec["input_loudness"] = ab.level_and_encode(raw_dir / f"{rec['file']}.raw.wav", mp3, work / "enc")
        rec["measures"] = vm.measure(mp3, ab.SCRIPT_TEXT, work / "wer", with_mos=a.mos)
        rec["measures"].pop("file", None)
        rec["mp3_bytes"] = mp3.stat().st_size
        rec["cost"] = gemini_cost(rec, rec["measures"]["duration_s"]) if rec["plugin"] == "gemini_tts" else {"free_tier_usd": 0.0, "note": "runs on a CPU; no per-use charge"}
        recs.append(rec)
        print(f"measured {mp3.name}", flush=True)
    errors = [json.loads(p.read_text()) for p in sorted(raw_dir.glob("*.error.json"))]
    recs.sort(key=lambda r: r["file"])
    (out / "README.txt").write_text(readme(recs, errors, a.notes))
    status = {"workflow": "voice-ab3", "script": ab.SCRIPT_TEXT, "caveat": vm.CAVEAT + " Nobody on the team can hear audio: nothing here claims how a clip sounds.",
              "arms": recs, "failed_arms": errors, "loudness": "every file: loudnorm to -16 LUFS, true peak -2.5 dBFS, 128 kbps mono MP3",
              "runner": ab.cpu_info(), "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    Path(a.status).write_text(json.dumps(status, indent=1))
    return 0


def readme(recs: list[dict], errors: list[dict], notes: str = "") -> str:
    L = ["VOICE A/B SET, ROUND THREE - American women's voices, the sample brand's script (fictional Lumavale Skin Studio, never published)",
         "", 'Script: "' + ab.SCRIPT_TEXT + '"', "",
         "How to listen: play the files in order at the same volume. All are levelled to the same loudness (-16 LUFS), 128 kbps mono MP3, no spoken labels.",
         "Round one's complaint was 'silly accent' and 'robotic'. Round one's first voice (bf_emma) was British; every file here is an American woman.",
         "Nobody on the team can hear audio. The numbers below describe the files; they do not say which one sounds better. Please tell us the letter you prefer",
         "and any word that is read wrongly (the brand 'Lumavale', 'lumavale dot example').",
         "Chatterbox files (C, D) carry Resemble AI's inaudible PerTh watermark, kept on. Their voice is a synthetic reference made by Kokoro (no real person's voice).",
         "Gemini files (A, B) are made by Google's Gemini speech models on the free tier (see docs/MODELS.md for terms, preview status and the data-use note).", ""]
    if notes:
        L += [notes, ""]
    for e in errors:
        L += [f"NOT PRODUCED: {e['file']}: {e['error']}", ""]
    for r in recs:
        m, w, j = r["measures"], r["measures"].get("whisper", {}), r["measures"].get("joins", {})
        L += [r["file"] + ".mp3", f"  model:      {r['model']}" + (f" ({r['gemini']['model']})" if r.get("gemini") and r["gemini"].get("model") else ""),
              f"  voice:      {r['voice']}", f"  settings:   {r['style']}" + (f"; pauses x{r['pause_scale']}" if r.get("pause_scale") not in (None, 1.0) else ""),
              f"  synthesis:  {r['synth_wall_s']:.0f} s wall" + (f", {r['gemini']['requests_used']} request(s) to Gemini" if r.get("gemini") else f" on {r['cpu'] or 'this machine'}, {r['nproc']} cores" + ("" if r.get("github_runner") else " [not a GitHub runner]")),
              "  cost:       " + ("$0 on the free tier; paid price would be about ${:.4f} for this clip".format(r["cost"]["paid_equivalent_usd"]) if "paid_equivalent_usd" in r["cost"] else "$0 (runs on a CPU)"),
              f"  length:     {m['duration_s']:.1f} s, {m['speaking_rate']['wpm_overall']:.0f} words/min overall, {m['speaking_rate']['wpm_while_speaking']:.0f} while speaking",
              f"  whisper.cpp heard the end as: \"{w.get('heard_tail', 'n/a')}\" (word error rate {w.get('wer_strict', 'n/a')}, {w.get('wer_adjusted', 'n/a')} adjusted for brand and spelling)",
              f"  joins:      {j.get('count', 0)} pauses; pitch jump across a pause median {j.get('pitch_jump_st_median')} st (max {j.get('pitch_jump_st_max')}), loudness jump median {j.get('loudness_jump_db_median')} dB (max {j.get('loudness_jump_db_max')})",
              f"  MOS proxy:  {m['mos_proxy'].get('utmos22', 'not available: ' + str(m['mos_proxy'].get('error'))) if 'mos_proxy' in m else 'not run'}",
              f"  listen for: {r['listen']}", ""]
    L += ["SUMMARY (measured on the MP3s; 'spread' = standard deviation of pitch in semitones; 'jumps' = pitch/loudness change across pauses, median)",
          "file                          secs  words/min  pitch Hz  spread  pauses>0.4s  jump st  jump dB  word errors (strict/adj)  MOS"]
    for r in recs:
        m, w, j = r["measures"], r["measures"].get("whisper", {}), r["measures"].get("joins", {})
        mos = m.get("mos_proxy", {}).get("utmos22", "-")
        L.append(f"{r['file']:<29} {m['duration_s']:>5.1f} {m['speaking_rate']['wpm_overall']:>10.0f} {m['pitch']['median_hz']:>9.0f} {m['pitch']['sd_semitones']:>7.2f} "
                 f"{m['pauses']['count_over_0_4s']:>12} {str(j.get('pitch_jump_st_median')):>8} {str(j.get('loudness_jump_db_median')):>8}  "
                 f"{str(w.get('wer_strict', 'n/a')):>8} /{str(w.get('wer_adjusted', 'n/a')):<8} {mos!s:>6}")
    L += ["", "Full numbers are in status/voice-ab3.json on the ci-status branch. Caution: " + __import__("voice_metrics").CAVEAT,
          "The MOS proxy (when present) is an automatic predictor trained on listener scores of read speech; treat it as a rough hint only."]
    return "\n".join(L) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("synth")
    s.add_argument("--arms", required=True)
    s.add_argument("--out", required=True)
    s.add_argument("--max-requests", type=int, default=2)
    f = sub.add_parser("finish")
    f.add_argument("--raw", required=True)
    f.add_argument("--out", required=True)
    f.add_argument("--work", default="/tmp/hk-ab2-work")
    f.add_argument("--status", default="voice-ab3.json")
    f.add_argument("--mos", action="store_true")
    f.add_argument("--notes", default="")
    a = ap.parse_args(argv)
    return {"synth": cmd_synth, "finish": cmd_finish}[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())
