#!/usr/bin/env python3
"""M4 + M5 render run: edit the demo script into one finished video, make 20 variants, run the gates, write evidence.

Usage: python ci/m4_render.py OUTDIR [--variants 20] [--quick]
Needs ffmpeg, whisper.cpp (HOOKYARD_WHISPER_CLI, HOOKYARD_WHISPER_MODEL) and pillow. Inputs are placeholders (render/demo):
a cartoon "presenter" clip driven by offline TTS speech, until the real voice and presenter plug-ins (M3) are merged.

Writes OUTDIR/status.json (the content of status/m4-render.json), OUTDIR/base.mp4, OUTDIR/variants/*.mp4, OUTDIR/contact_sheet.jpg.
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "engine"), str(ROOT), str(ROOT / "render" / "demo")]

import placeholder  # noqa: E402
from hookyard_engine.departments import edit, variants as var  # noqa: E402
from hookyard_engine.media import variantlog  # noqa: E402
from hookyard_engine.media.ffmpeg import MediaError, ffmpeg, probe  # noqa: E402

ASSETS = ROOT / "render" / "demo" / "assets"
CPU_COUNT = os.cpu_count()


def sha(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:16]


def condensed(gates: dict) -> dict:
    return {"ok": gates["ok"], "failed": gates["failed"], "values": {k: v["value"] for k, v in gates["gates"].items()}}


def capacity(m: dict, minutes: int = 2000, weeks_per_month: float = 4.345) -> dict:
    """What one free Actions month (2,000 minutes, private repo) renders at the speeds measured in this run.
    Seconds are wall-clock on this runner (Actions bills wall minutes, rounded up per job, so batch many videos per job)."""
    secs = minutes * 60
    base, var = m["base_wall_s"], m["variant_wall_s"]
    pair = base + 20 * var                                   # one base video plus its 20 variants
    reel_week = 62 * base + 1240 * var                       # the reel's weekly volume: 62 base videos x 20 hooks
    return {"minutes_per_month": minutes, "base_only_per_month": int(secs // base), "variants_only_per_month": int(secs // var),
            "base_plus_20_variants_s": round(pair, 1), "bases_per_month_with_20_variants_each": int(secs // pair),
            "variants_per_month_in_that_mix": int(secs // pair) * 20,
            "reel_week_minutes": round(reel_week / 60, 1), "reel_week_fits_free_month": reel_week * weeks_per_month / 60 <= minutes,
            "free_month_covers_reel_weeks": round(secs / reel_week, 2),
            "note": "render and checks only; add about 1 minute of job setup per batch (tools restored from cache) and round each job up to a whole minute"}


def contact_sheet(base: Path, variants: list[tuple[str, Path]], out: Path, work: Path) -> None:
    from PIL import Image, ImageDraw, ImageFont

    fw, fh = 216, 384
    font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 16)
    cols = 5
    items = [(f"base {t}s", base, t) for t in (0.5, 2, 5, 12, 20)] + [(f"Hook {ltr} 1s", p, 1.0) for ltr, p in variants]
    rows = (len(items) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * (fw + 8) + 8, rows * (fh + 30) + 8), (20, 20, 24))
    d = ImageDraw.Draw(sheet)
    for i, (name, path, t) in enumerate(items):
        png = work / f"cs_{i}.png"
        ffmpeg("-ss", t, "-i", path, "-frames:v", 1, "-vf", f"scale={fw}:{fh}", png)
        x, y = 8 + (i % cols) * (fw + 8), 8 + (i // cols) * (fh + 30)
        sheet.paste(Image.open(png), (x, y + 24))
        d.text((x, y + 2), name, font=font, fill=(255, 255, 255))
    sheet.save(out, quality=82)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("outdir")
    ap.add_argument("--variants", type=int, default=20)
    ap.add_argument("--no-music-check", action="store_true")
    args = ap.parse_args()
    out = Path(args.outdir)
    work = out / "work"
    shutil.rmtree(out, ignore_errors=True)
    work.mkdir(parents=True)
    cpu_model = next((l.split(":", 1)[1].strip() for l in Path("/proc/cpuinfo").read_text().splitlines() if l.startswith("model name")), "?")
    status: dict = {"ok": False, "stage": "start", "error_classes": [], "cpu_count": CPU_COUNT, "cpu_model": cpu_model,
                    "inputs": "placeholders (render/demo): cartoon presenter + offline TTS speech",
                    "ffmpeg": subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True).stdout.splitlines()[0]}
    t_all = time.monotonic()

    def finish(code: int) -> int:
        status["total_wall_s"] = round(time.monotonic() - t_all, 1)
        (out / "status.json").write_text(json.dumps(status, indent=1))
        return code

    try:
        script = json.loads((ROOT / "render/demo/script.json").read_text())
        hooks = json.loads((ROOT / "render/demo/hooks.json").read_text())
        # ---- placeholder inputs
        status["stage"] = "inputs"
        t0 = time.monotonic()
        presenter = work / "presenter.mp4"
        placeholder.make_presenter(str(ASSETS / "voice.flac"), str(presenter))
        products = placeholder.make_products(str(work / "products"))
        clips = []
        for i, text in enumerate(hooks[: args.variants]):
            v = work / f"hookclip_{chr(65 + i)}.mp4"
            placeholder.make_presenter(str(ASSETS / f"hook_{chr(65 + i)}.flac"), str(v), hue=(i * 7) % 40, tail=0.0)
            clips.append(var.HookClip(i + 1, text, str(v), str(ASSETS / f"hook_{chr(65 + i)}.flac")))
        status["input_generation_s"] = round(time.monotonic() - t0, 1)

        # ---- M4: edit
        status["stage"] = "edit"
        inp = edit.EditInputs(str(presenter), str(ASSETS / "voice.flac"), script["shots"], broll=products, vocab="Fernlight Trail Flask.")
        base = edit.edit_video(inp, work / "edit")
        shutil.copy(base.path, out / "base.mp4")
        info = probe(out / "base.mp4")
        status["edit"] = {
            "ok": base.gates["ok"], "attempts": len(base.attempts), "attempt_failures": [a["failed"] for a in base.attempts],
            "gates": condensed(base.gates), "word_error_rate": base.wer, "duration_s": round(info.duration_s, 2),
            "size_bytes": info.size_bytes, "bitrate_kbps": round(info.size_bytes * 8 / info.duration_s / 1000),
            "hook_end_s": base.hook_end_s, "broll": base.broll, "music": base.music, "ai_label": base.ai_label,
            "caption_words": len(base.words), "caption_bbox": base.extents.get("caption"), "label_bbox": base.extents.get("label"),
            "timings": base.timings, "measured": base.gates.get("measured")}
        if not base.gates["ok"]:
            raise MediaError("base video failed its gates twice")

        # ---- M5: variants, with a deliberate failure to prove isolation and resume
        status["stage"] = "variants"
        ref = var.BaseRef.from_base(base, vocab="Fernlight Trail Flask.")
        store = var.DirStore(out / "variants")
        broken = clips[6]                                   # variant G: give it a corrupt voice file on the first pass
        good_audio = broken.audio
        (work / "corrupt.wav").write_bytes(b"not audio")
        broken.audio = str(work / "corrupt.wav")
        t0 = time.monotonic()
        first = var.make_variants(ref, clips, store, work / "var", limit=args.variants)
        t_first = time.monotonic() - t0
        hashes_before = {r["letter"]: sha(store.path_for(r["letter"])) for r in store.existing() if r["state"] == "done"}
        mtimes_before = {l: store.path_for(l).stat().st_mtime_ns for l in hashes_before}
        broken.audio = good_audio
        t0 = time.monotonic()
        second = var.make_variants(ref, clips, store, work / "var", limit=args.variants)
        t_second = time.monotonic() - t0
        untouched = all(store.path_for(l).stat().st_mtime_ns == m for l, m in mtimes_before.items())
        rows = store.existing()
        done = [r for r in rows if r["state"] == "done"]
        per = [r["record"] for r in done]
        one = per[0] if per else {}
        status["variants"] = {
            "requested": args.variants, "done": len(done), "failed": len(rows) - len(done), "letters": sorted(r["letter"] for r in done),
            "first_pass": {k: first[k] for k in ("made", "failed")}, "second_pass": {k: second[k] for k in ("made", "failed", "skipped_done")},
            "resume_left_finished_files_untouched": untouched, "hash_of_stored_variants_unchanged": all(
                sha(store.path_for(l)) == h for l, h in hashes_before.items()),
            "all_gates_ok": all(r["gates"]["ok"] for r in per), "all_joins_ok": all(r["join"]["ok"] for r in per),
            "body_video_identical": all(r["join"]["body"]["video_identical"] for r in per),
            "join_audio_peak_max": max(r["join"]["audio"]["peak_10ms"] for r in per) if per else None,
            "join_audio_step_max": max(r["join"]["audio"]["max_step_5ms"] for r in per) if per else None,
            "body_audio_diff_db_worst": max(r["join"]["body"]["audio_diff_db"] for r in per) if per else None,
            "durations_s": sorted({round(r["duration_s"], 2) for r in per}),
            "hook_wer_mean": round(sum(r["hook_wer"] for r in per) / max(1, len(per)), 4),
            "per_variant": {r["letter"]: {"gates": condensed(r["record"]["gates"]), "join": r["record"]["join"],
                                          "hook_s": r["record"]["hook_s"], "timings": r["record"]["timings"], "bytes": r["record"]["bytes"]}
                            for r in done},
            "one_variant_timings": one.get("timings"), "wall_pass1_s": round(t_first, 1), "wall_pass2_s": round(t_second, 1)}

        # ---- music (off by default): prove the on-path with a synthetic test tone, not a real track
        if not args.no_music_check:
            status["stage"] = "music"
            tone = work / "test_tone_not_music.wav"
            ffmpeg("-f", "lavfi", "-i", "sine=f=220:d=40,volume=0.5", "-f", "lavfi", "-i", "sine=f=330:d=40,volume=0.5",
                   "-filter_complex", "amix=inputs=2:normalize=0", "-ar", 48000, tone)
            minp = edit.EditInputs(str(presenter), str(ASSETS / "voice.flac"), script["shots"], broll=products, vocab="Fernlight Trail Flask.",
                                   music={"enabled": True, "tracks": [{"id": "t", "path": str(tone), "title": "synthetic tone", "rights_confirmed": True}]})
            mb = edit.edit_video(minp, work / "edit_music")
            off = edit.edit_video(edit.EditInputs(str(presenter), str(ASSETS / "voice.flac"), script["shots"], vocab="Fernlight Trail Flask.",
                                                  music={"enabled": True, "tracks": [{"id": "t", "path": str(tone), "title": "x"}]}),
                                  work / "edit_norights") if False else None
            status["music_check"] = {"ok": mb.gates["ok"] and mb.music.get("music") == "on", "note": {k: v for k, v in mb.music.items() if k != "path"},
                                     "gates": condensed(mb.gates)}
            shutil.copy(mb.path, out / "base_music_test.mp4")

        # ---- evidence
        status["stage"] = "contact_sheet"
        contact_sheet(out / "base.mp4", [(r["letter"], store.path_for(r["letter"])) for r in sorted(done, key=lambda r: r["letter"])],
                      out / "contact_sheet.jpg", work)
        v = status["variants"]
        status["ok"] = bool(status["edit"]["ok"] and v["done"] == args.variants and v["all_gates_ok"] and v["all_joins_ok"]
                            and v["body_video_identical"] and v["resume_left_finished_files_untouched"]
                            and status.get("music_check", {"ok": True})["ok"])
        status["stage"] = "done"
        # ---- capacity maths: seconds measured on this machine
        b, one_t = status["edit"]["timings"], (one.get("timings") or {"wall_s": 0, "cpu_s": 0})
        steps = one_t.get("steps", {})
        render_only = {k: round(sum(steps.get(n, {}).get(k, 0) for n in ("hook_cut", "hook_render", "assemble")), 2) for k in ("wall_s", "cpu_s")}
        allv = [r["record"]["timings"] for r in done]
        mean = lambda key: round(sum(t[key] for t in allv) / max(1, len(allv)), 2)  # noqa: E731
        status["measure"] = {"base_wall_s": b["wall_s"], "base_cpu_s": b["cpu_s"], "base_single_attempt": status["edit"]["attempts"] == 1,
                             "variant_wall_s": mean("wall_s"), "variant_cpu_s": mean("cpu_s"), "variant_render_only": render_only,
                             "variant_first_wall_s": one_t["wall_s"], "variants_timed": len(allv)}
        status["capacity"] = capacity(status["measure"])
        return finish(0 if status["ok"] else 1)
    except Exception as exc:  # noqa: BLE001
        status["error_classes"].append(type(exc).__name__)
        status["error"] = str(exc)[:300]
        return finish(1)


if __name__ == "__main__":
    sys.exit(main())
