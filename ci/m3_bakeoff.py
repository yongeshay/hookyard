"""M3 bake-off runner (runs inside GitHub Actions, where the Modal secrets are).

  python ci/m3_bakeoff.py --candidate musetalk --budget-gpu-s 300 --clip-s 5 --out out/ \
      --status-in prev_bakeoff.json --status-out bakeoff.json --usage-out usage.json

Candidates: voice (CPU only, on the runner), faces (SDXL gallery), musetalk, latentsync, echomimic,
cleanup:<engine>[,<engine>] (delete that engine's cached weights from the Volume; no compute).

Writes: per-candidate metrics merged into the bake-off status, sample files under out/samples/, and a usage file
(Modal container seconds per call) that ci/modal_ledger.py turns into dollars. Errors are recorded as class names
only. Nothing secret is printed.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import traceback
from datetime import datetime, timezone

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path[:0] = [ROOT, os.path.join(ROOT, "engine")]

from gpu import budget, capacity  # noqa: E402
from gpu.engines import CPU_CAPABLE, ENGINES, FACES, target  # noqa: E402

# Demo lines for the fictional brand, presenter voice, allowed claims only (see ci/pipeline_smoke.py DEMO).
LINES = {
    3: "Meet the Fernwick Clip Lamp. Three brightness levels.",
    5: "This is the Fernwick Clip Lamp. It clips onto desks and folds flat.",
    25: ("This is the Fernwick Clip Lamp, a small rechargeable light for desks, shelves and bed frames. "
         "It charges over USB-C, so the cable you already have works. Pick from three brightness levels, "
         "then switch between warm and cool light. When you are done, it folds flat to fit in a bag. "
         "And it is priced under thirty dollars. Have a look at the link below."),
}
GPU_CALL_CAP_S = 900
SYNCNET_PASS_CONF = 3.0   # SyncNet confidence; real talking video is usually ~6-8, unsynced ~0-2
SYNCNET_MAX_OFFSET = 3    # frames
PREPARE_TIMEOUT_S = 1800


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def err_name(exc: BaseException) -> str:
    return type(exc).__name__


SECRETISH = re.compile(r"(ak-|as-|hf_|ghp_|gho_|ghs_|AIza)[A-Za-z0-9_-]{6,}")


def err_detail(exc: BaseException) -> dict:
    """Short, scrubbed message plus the last few file:line frames, so a failure can be diagnosed from ci-status."""
    tb = traceback.extract_tb(exc.__traceback__)[-4:]
    msg = SECRETISH.sub("[redacted]", str(exc))[:300]
    return {"message": msg, "where": [f"{os.path.basename(f.filename)}:{f.lineno}:{f.name}" for f in tb]}


class Run:
    def __init__(self, args):
        self.args = args
        self.calls: list[dict] = []
        self.gpu_budget = budget.GpuBudget(args.budget_gpu_s, min_call_s=20)
        self.samples = os.path.join(args.out, "samples")
        os.makedirs(self.samples, exist_ok=True)

    # -------------------------------------------------------------- modal helpers
    def prepare(self, app_name: str) -> dict:
        import modal
        f = modal.Function.from_name(app_name, "prepare")
        t = time.time()
        call = f.spawn()
        try:
            out = call.get(timeout=PREPARE_TIMEOUT_S)
        except TimeoutError:
            call.cancel()
            raise
        finally:
            self.calls.append({"gpu": None, "seconds": round(time.time() - t, 2), "cores": 1.0, "mem_gib": 4.0,
                               "what": f"{app_name}.prepare"})
        return out

    def gpu_call(self, app_name: str, cls_name: str, method: str, gpu: str | None, *a):
        """Call a model container (GPU, or CPU-only when gpu is None) under the run's container-seconds budget."""
        import modal
        timeout = self.gpu_budget.timeout_for_next(GPU_CALL_CAP_S)
        obj = modal.Cls.from_name(app_name, cls_name).with_options(timeout=timeout)()
        t = time.time()
        call = getattr(obj, method).spawn(*a)
        try:
            out = call.get(timeout=timeout + 60)  # +60: container boot happens before the function timeout starts
        except TimeoutError:
            call.cancel()
            raise
        finally:
            wall = time.time() - t
            self.gpu_budget.spend(wall)
            cores = budget.DEFAULT_CORES if gpu else budget.CPU_ENGINE_CORES
            mem = budget.DEFAULT_MEM_GIB if gpu else budget.CPU_ENGINE_MEM_GIB
            self.calls.append({"gpu": gpu, "seconds": round(wall, 2), "cores": cores, "mem_gib": mem,
                               "what": f"{app_name}.{cls_name}.{method}"})
        return out, wall

    @staticmethod
    def volume_gib() -> float | None:
        try:
            import modal
            total = 0
            for name in ("hookyard-weights", "hookyard-data"):
                vol = modal.Volume.from_name(name, create_if_missing=True)
                total += sum(getattr(e, "size", 0) or 0 for e in vol.listdir("/", recursive=True))
            return round(total / 2**30, 3)
        except Exception:  # noqa: BLE001
            return None

    # -------------------------------------------------------------- voice
    def voice(self, presenter_id: str | None = None, seconds: int = 5) -> tuple[bytes, dict]:
        from hookyard_engine.casting import cast_voice
        from plugins.avatar.modal_presenter import load_gallery
        from plugins.voice import _kokoro_core as k
        group = None
        if presenter_id:
            group = next((p["voice_group"] for p in load_gallery()["presenters"] if p["id"] == presenter_id), None)
        v = cast_voice(presenter_id or "bakeoff", k.VOICES, group)
        t = time.time()
        out = k.synthesize(LINES[seconds], v["id"])
        return out["wav"], {"voice_id": v["id"], "duration_s": out["duration_s"], "synth_s": round(time.time() - t, 2),
                            "words": len(out["words"]), "timed_words": sum(1 for w in out["words"] if w["start"] is not None)}

    def run_voice(self) -> dict:
        from plugins.voice import _kokoro_core as k
        res = {"engine": "kokoro-82m", "licence": "Apache-2.0", "where": "GitHub Actions runner CPU (free)",
               "voices": {}}
        k.synthesize("Warm up.", "af_heart")  # first call loads the model; do not count it
        total_audio = total_synth = 0.0
        for vid in ("af_heart", "am_michael", "bf_emma", "bm_george"):
            t = time.time()
            out = k.synthesize(LINES[5], vid)
            dt = time.time() - t
            total_audio += out["duration_s"]
            total_synth += dt
            path = os.path.join(self.samples, f"voice-{vid}.wav")
            open(path, "wb").write(out["wav"])
            res["voices"][vid] = {"duration_s": out["duration_s"], "synth_s": round(dt, 2),
                                  "words": len(out["words"]), "first_words": out["words"][:4]}
        res["realtime_factor"] = round(total_synth / total_audio, 3)  # < 1 means faster than real time
        res["ran"] = True
        return res

    # -------------------------------------------------------------- faces
    def run_faces(self) -> dict:
        from plugins.avatar.modal_presenter import load_gallery
        gallery = load_gallery()
        app_name, gpu = target(FACES, self.args.device)
        res = {"model": FACES["module"], "licence": FACES["licence"], "gpu": gpu, "device": self.args.device}
        prep = self.prepare(app_name)
        res["prepare"] = prep
        ids = self.args.faces.split(",") if self.args.faces else [p["id"] for p in gallery["presenters"]]
        faces, wall, timings, notes = [], 0.0, {"load_s": None, "generate_s": 0.0}, []
        for pid in ids:  # one call per face: each call stays under the per-call cap and the budget is checked each time
            try:
                o, w = self.gpu_call(app_name, FACES["cls"], "generate", gpu, gallery, [pid], self.args.steps or None)
            except budget.BudgetRefused as exc:
                notes.append(f"stopped before {pid}: {exc}")
                break
            faces += o["faces"]
            wall += w
            timings["load_s"] = timings["load_s"] or o["timings"]["load_s"]
            timings["generate_s"] += o["timings"]["generate_s"]
        if not faces:
            raise budget.BudgetRefused("no budget for a single face")
        out = {"faces": faces, "timings": timings}
        if notes:
            res["notes"] = notes
        import cv2
        import numpy as np
        for f in out["faces"]:
            img = cv2.imdecode(np.frombuffer(f["png"], np.uint8), cv2.IMREAD_COLOR)
            cv2.imwrite(os.path.join(self.samples, f"{f['id']}.jpg"), img, [cv2.IMWRITE_JPEG_QUALITY, 85])
            json.dump(f["meta"], open(os.path.join(self.samples, f"{f['id']}.json"), "w"), indent=2)
        cores = budget.DEFAULT_CORES if gpu else budget.CPU_ENGINE_CORES
        mem = budget.DEFAULT_MEM_GIB if gpu else budget.CPU_ENGINE_MEM_GIB
        res.update({"ran": True, "faces": len(out["faces"]), "ids": [f["id"] for f in out["faces"]],
                    "wall_s": round(wall, 2), "timings": out["timings"],
                    "est_cost_usd": budget.call_cost(gpu, wall, cores, mem),
                    "seconds_per_face": round(out["timings"]["generate_s"] / max(len(out["faces"]), 1), 2)})
        return res

    # -------------------------------------------------------------- talking heads
    def portrait(self, presenter_id: str) -> bytes:
        import modal
        vol = modal.Volume.from_name("hookyard-data")
        return b"".join(vol.read_file(f"/presenters/{presenter_id}.png"))

    def run_engine(self, name: str) -> dict:
        eng = ENGINES[name]
        a = self.args
        app_name, gpu = target(eng, a.device)
        cores = budget.DEFAULT_CORES if gpu else budget.CPU_ENGINE_CORES
        mem = budget.DEFAULT_MEM_GIB if gpu else budget.CPU_ENGINE_MEM_GIB
        res = {"engine": name, "licence": eng["licence"], "gpu": gpu, "device": a.device, "clip_s_target": a.clip_s,
               "presenter_id": a.presenter, "engine_opts": json.loads(a.engine_opts or "{}")}
        wav, vmeta = self.voice(a.presenter, a.clip_s)
        res["voice"] = vmeta
        portrait = self.portrait(a.presenter)
        res["prepare"] = self.prepare(app_name)
        renders = []
        for i in range(a.repeat):
            try:
                out, wall = self.gpu_call(app_name, eng["cls"], "render", gpu, portrait, wav,
                                          {"presenter_id": a.presenter, **json.loads(a.engine_opts or "{}")})
            except budget.BudgetRefused as exc:
                res.setdefault("notes", []).append(f"repeat {i + 1} skipped: {exc}")
                break
            renders.append((out, wall))
            path = os.path.join(self.samples, f"{name}-{a.device}-{a.presenter}-{a.clip_s}s.mp4")
            open(path, "wb").write(out["mp4"])
        if not renders:
            raise budget.BudgetRefused("no GPU budget left for a render")
        out, wall = renders[0]
        dur = out["duration_s"]
        warm_render = min(r[0]["timings"]["render_s"] for r in renders)
        cold = max(wall - out["timings"]["render_s"], 0.0)  # boot + image pull + model load on the first call
        res.update({
            "ran": True, "duration_s": dur, "first_call_wall_s": round(wall, 2), "timings_first": out["timings"],
            "timings_warm": renders[-1][0]["timings"], "cold_start_s": round(cold, 2),
            "gpu_s_per_s_first_call": round((wall + budget.SCALEDOWN_S) / dur, 3),
            "gpu_s_per_s_warm": round(warm_render / dur, 3),
            "est_cost_first_call_usd": budget.call_cost(gpu, wall, cores, mem),
            "est_cost_per_footage_minute_usd": round(60 * warm_render / dur * capacity.rate_per_s(gpu), 4),
            "mp4_bytes": len(out["mp4"]), "meta": out.get("meta", {}),
        })
        res["ai_flag_in_metadata"] = self.check_flag(path)
        res["syncnet"] = self.syncnet(out["mp4"])
        try:
            sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
            from m3_sync_score import score_video
            res["sync"] = score_video(path)
        except Exception as exc:  # noqa: BLE001
            res["sync"] = {"error": err_name(exc), "detail": err_detail(exc)}
        return res

    @staticmethod
    def face_crop(mp4: bytes, side_out: int = 320) -> bytes:
        """Square crop around the face (2x the face box), scaled to side_out, audio kept. Makes the S3FD tracker
        in SyncEval about 10x cheaper than scanning a full 720x1280 frame. Falls back to the input."""
        import tempfile

        import cv2

        from gpu.hk_media import FaceMesh
        with tempfile.TemporaryDirectory() as d:
            src, dst = os.path.join(d, "in.mp4"), os.path.join(d, "out.mp4")
            open(src, "wb").write(mp4)
            cap = cv2.VideoCapture(src)
            ok, frame = cap.read()
            cap.release()
            pts = FaceMesh(static=True).points(frame) if ok else None
            if pts is None:
                return mp4
            h, w = frame.shape[:2]
            (x1, y1), (x2, y2) = pts.min(axis=0), pts.max(axis=0)
            side = int(min(max(x2 - x1, y2 - y1) * 2.0, w, h))
            cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
            left = int(min(max(cx - side / 2, 0), w - side))
            top = int(min(max(cy - side / 2, 0), h - side))
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", src, "-vf",
                            f"crop={side}:{side}:{left}:{top},scale={side_out}:{side_out}", "-c:v", "libx264",
                            "-crf", "18", "-c:a", "copy", dst], check=True)
            return open(dst, "rb").read()

    def syncnet(self, mp4: bytes) -> dict:
        """SyncNet confidence from the SyncEval class (CPU, in the latentsync-cpu app). Never fails the run."""
        import modal
        t = time.time()
        try:
            small = self.face_crop(mp4)
            call = modal.Cls.from_name("hookyard-latentsync-cpu", "SyncEval")().score.spawn(small)
            out = call.get(timeout=600)
        except Exception as exc:  # noqa: BLE001
            return {"error": err_name(exc), "detail": err_detail(exc)}
        finally:
            self.calls.append({"gpu": None, "seconds": round(time.time() - t, 2), "cores": 4.0, "mem_gib": 8.0,
                               "what": "hookyard-latentsync-cpu.SyncEval.score"})
        conf, off = out.get("syncnet_conf"), out.get("av_offset_frames")
        out["pass"] = bool(conf is not None and off is not None and conf >= SYNCNET_PASS_CONF and abs(off) <= SYNCNET_MAX_OFFSET)
        return out

    def rescore(self, sample_dir: str) -> dict:
        """Score every mp4 already on the samples branch (fetched into sample_dir) without re-rendering."""
        res = {}
        for root, _, files in os.walk(sample_dir):
            for f in sorted(files):
                if f.endswith(".mp4"):
                    res[f] = self.syncnet(open(os.path.join(root, f), "rb").read())
        return res

    @staticmethod
    def check_flag(path: str) -> bool:
        try:
            out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags", "-of", "json", path],
                                 capture_output=True, text=True, check=True).stdout
            return "ai_generated_presenter" in out
        except Exception:  # noqa: BLE001
            return False

    def cleanup(self, engines: list[str]) -> dict:
        import modal
        vol = modal.Volume.from_name("hookyard-weights")
        done = {}
        for e in engines:
            path = {"faces": "/sdxl", "faces-vae": "/sdxl-vae-fp16-fix"}.get(e, f"/{e}")
            try:
                vol.remove_file(path, recursive=True)
                done[e] = "removed"
            except Exception as exc:  # noqa: BLE001
                done[e] = err_name(exc)
        return done


def choose(cands: dict) -> tuple[str | None, str | None, str]:
    """Winner = cheapest per footage minute among engines that ran and passed the sync check; fallback = next.
    If none passed, rank by sync_r among those that ran (and say so)."""
    ran = {k: v for k, v in cands.items() if k.split("@")[0] in ENGINES and "_last_failure" not in k and v.get("ran")}
    def ok(v):  # SyncNet when we have it (stronger), else the mouth/loudness proxy
        sn = v.get("syncnet") or {}
        return sn["pass"] if "pass" in sn else bool(v.get("sync", {}).get("pass"))
    passed = [k for k, v in ran.items() if ok(v)]
    if passed:
        order = sorted(passed, key=lambda k: ran[k]["est_cost_per_footage_minute_usd"])
        why = "cheapest per footage minute among engines that passed the sync check"
    elif ran:
        order = sorted(ran, key=lambda k: -(ran[k].get("sync", {}).get("sync_r") or -9))
        why = "no engine passed the sync check; ranked by sync_r only"
    else:
        return None, None, "no engine ran"
    return order[0], (order[1] if len(order) > 1 else None), why


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--candidate", required=True)
    ap.add_argument("--budget-gpu-s", type=float, default=0)
    ap.add_argument("--clip-s", type=int, default=3, choices=sorted(LINES))
    ap.add_argument("--presenter", default="p01")
    ap.add_argument("--repeat", type=int, default=2)
    ap.add_argument("--device", default="t4", choices=["t4", "cpu"])
    ap.add_argument("--faces", default="", help="comma list of presenter ids for the faces candidate (default all)")
    ap.add_argument("--steps", type=int, default=0, help="override diffusion steps for the faces candidate")
    ap.add_argument("--engine-opts", default="{}", help='JSON passed to render(), e.g. {"steps": 10}')
    ap.add_argument("--sample-dir", default="samples-in", help="where the workflow put the samples branch (rescore)")
    ap.add_argument("--out", default="out")
    ap.add_argument("--status-in", default="")
    ap.add_argument("--status-out", required=True)
    ap.add_argument("--usage-out", required=True)
    args = ap.parse_args(argv)
    os.makedirs(args.out, exist_ok=True)

    status = {}
    if args.status_in and os.path.exists(args.status_in):
        try:
            status = json.load(open(args.status_in))
        except ValueError:
            status = {}
    status.setdefault("candidates", {})
    run = Run(args)
    cand = args.candidate
    key = cand if (args.device == "t4" or cand in ("voice",) or cand.startswith("cleanup:")) else f"{cand}@cpu"
    t0 = time.time()
    try:
        if cand == "voice":
            res = run.run_voice()
        elif cand == "faces":
            res = run.run_faces()
        elif cand in ENGINES:
            if args.device == "cpu" and cand not in CPU_CAPABLE:
                raise ValueError(f"{cand} has no CPU variant")
            res = run.run_engine(cand)
        elif cand == "rescore":
            res = {"ran": True, "scores": run.rescore(args.sample_dir)}
        elif cand.startswith("cleanup:"):
            res = {"cleanup": run.cleanup(cand.split(":", 1)[1].split(",")), "ran": True}
        else:
            raise ValueError(f"unknown candidate {cand}")
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()  # our own code paths only; no secret is ever in scope here
        prev = status["candidates"].get(key, {})
        res = {"ran": False, "error_class": err_name(exc), "error_detail": err_detail(exc),
               "previous_success": prev if prev.get("ran") else None}
        if cand in ENGINES:
            res.update({"engine": cand, "licence": ENGINES[cand]["licence"], "gpu": ENGINES[cand]["gpu"]})
    res.update({"updated": now(), "commit": os.environ.get("GITHUB_SHA", ""), "run_wall_s": round(time.time() - t0, 1),
                "modal_calls": run.calls, "budget_gpu_s": args.budget_gpu_s})
    if cand == "rescore":
        status["last_rescore"] = res
        for f, sc in res.get("scores", {}).items():  # attach to the candidate that made the file
            for k, v in status["candidates"].items():
                if v.get("ran") and f.startswith(k.split("@")[0]) and (("@cpu" in k) == ("-cpu-" in f)):
                    v["syncnet"] = sc
    elif not cand.startswith("cleanup:"):
        # keep a successful earlier result visible if a later attempt failed
        if not res.get("ran") and status["candidates"].get(key, {}).get("ran"):
            status["candidates"][key + "_last_failure"] = res
        else:
            status["candidates"][key] = res
            status["candidates"].pop(key + "_last_failure", None)
    else:
        status["last_cleanup"] = res
    winner, fallback, why = choose(status["candidates"])
    status.update({"updated": now(), "winner": winner, "fallback": fallback, "choice_rule": why,
                   "metric_note": "sync = mouth-opening vs loudness correlation; a weak proxy (see ci/m3_sync_score.py)"})
    json.dump(status, open(args.status_out, "w"), indent=2, sort_keys=True)
    vol = run.volume_gib() if run.calls or cand.startswith("cleanup:") else None
    json.dump({"calls": run.calls, "volume_gib": vol, "note": f"m3-bakeoff {cand}"}, open(args.usage_out, "w"))
    print(json.dumps({"candidate": cand, "ran": res.get("ran"), "error_class": res.get("error_class"),
                      "calls": run.calls, "winner": winner}))
    # copy small result json next to samples for the samples branch
    shutil.copy(args.status_out, os.path.join(run.samples, "bakeoff.json"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
