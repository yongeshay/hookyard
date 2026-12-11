"""Talking presenter on Modal (GPU, or CPU containers while the account has no GPU access). HOOKYARD_AVATAR=modal_presenter.

- Faces: the synthetic gallery in plugins/avatar/presenters.json; portraits are read from the Modal Volume
  `hookyard-data` at /presenters/<id>.png (made once by gpu/app_faces.py).
- Engine: HOOKYARD_AVATAR_ENGINE = musetalk | latentsync | echomimic (default: gpu.engines.DEFAULT_ENGINE).
- Device: HOOKYARD_AVATAR_DEVICE = t4 (default) | cpu (CPU variant app, much slower; for accounts without GPU access).
- Monthly budget: every remote call first checks the Modal ledger for this calendar month against
  HOOKYARD_MODAL_MONTHLY_USD (hookyard_engine/budgets.py); over it, the call is refused and the job waits.
- Budget: refuses to run unless HOOKYARD_MODAL_GPU_S (model-container seconds this process may use) is set; calls get a
  timeout from what is left and are cancelled when they run over. Workflows also reserve the worst case on the spend
  ledger before starting (gpu/budget.py, ci/modal_ledger.py).
- Speed for estimates: HOOKYARD_MODAL_S_PER_S (container seconds per second of footage, measured in M3: 93.6 for
  MuseTalk on an 8-core CPU container) and HOOKYARD_MODAL_COLD_S (boot + model load, measured: 70).
Every clip carries ai_generated_presenter=true in its MP4 metadata and in Media.meta.
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time

from gpu import budget as gbudget
from gpu.budget import BudgetRefused, GpuBudget
from gpu.engines import CPU_CAPABLE, DEFAULT_ENGINE, ENGINES, target
from hookyard_engine.slots import Avatar, Media

GALLERY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "presenters.json")
CALL_CAP_S = 900          # the deployed classes' own timeout (gpu/hk_modal.py GPU_TIMEOUT)
SYNC_APP, SYNC_CLS = "hookyard-latentsync-cpu", "SyncEval"
SYNC_CORES, SYNC_MEM = 4.0, 8.0
SYNC_PASS_CONF, SYNC_MAX_OFFSET = 3.0, 3


def load_gallery() -> dict:
    with open(GALLERY) as fh:
        return json.load(fh)


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name) or default)
    except ValueError:
        return default


class Plugin(Avatar):
    name = "modal_presenter"
    renders_mp4 = True
    paid = True              # spends Modal credit: every remote call is checked against the Modal monthly budget first
    _budget: GpuBudget | None = None

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self._usage: list[dict] = []

    # ------------------------------------------------------------------ config
    def list_avatars(self) -> list[dict]:
        return [{"id": p["id"], "name": p["name"], "voice_group": p["voice_group"]}
                for p in load_gallery()["presenters"]]

    def engine(self) -> str:
        e = (os.environ.get("HOOKYARD_AVATAR_ENGINE") or DEFAULT_ENGINE).strip().lower()
        if e not in ENGINES:
            raise ValueError(f"unknown avatar engine {e!r}; known: {sorted(ENGINES)}")
        return e

    def device(self) -> str:
        d = (os.environ.get("HOOKYARD_AVATAR_DEVICE") or "t4").strip().lower()
        if d == "cpu" and self.engine() not in CPU_CAPABLE:
            raise ValueError(f"{self.engine()} has no CPU variant")
        return d

    def _resources(self) -> tuple[str | None, float, float]:
        _app, gpu = target(ENGINES[self.engine()], self.device())
        if gpu:
            return gpu, gbudget.DEFAULT_CORES, gbudget.DEFAULT_MEM_GIB
        return None, gbudget.CPU_ENGINE_CORES, gbudget.CPU_ENGINE_MEM_GIB

    def budget(self) -> GpuBudget:
        if self._budget is None:
            gpu_s = _env_float("HOOKYARD_MODAL_GPU_S", 0.0)
            if gpu_s <= 0:
                raise BudgetRefused("HOOKYARD_MODAL_GPU_S is not set: no Modal GPU budget for this process")
            self._budget = GpuBudget(gpu_s, min_call_s=20)
        return self._budget

    def speed(self) -> tuple[float, float]:
        return _env_float("HOOKYARD_MODAL_S_PER_S", 93.6), _env_float("HOOKYARD_MODAL_COLD_S", 70.0)

    def estimate_usd(self, footage_s: list[float]) -> float:
        """One container: cold start once, then every clip at the measured warm rate (plus scaledown, plus 10%)."""
        s_per_s, cold = self.speed()
        gpu, cores, mem = self._resources()
        return gbudget.call_cost(gpu, cold + s_per_s * sum(footage_s), cores, mem)

    def usage(self) -> list[dict]:
        return list(self._usage)

    def portrait(self, avatar_id: str) -> bytes:
        import modal
        vol = modal.Volume.from_name("hookyard-data")
        return b"".join(vol.read_file(f"/presenters/{avatar_id}.png"))

    # ------------------------------------------------------------------ rendering
    def _media(self, out: dict, avatar_id: str) -> Media:
        meta = {**out.get("meta", {}), "ai_generated_presenter": True, "presenter_id": avatar_id,
                "engine": self.engine(), "device": self.device(), "timings": out.get("timings", {})}
        return Media(out["mp4"], duration_s=out["duration_s"], mime="video/mp4", meta=meta)

    def render(self, avatar_id: str, audio: Media, script: str) -> Media:
        return self.render_many(avatar_id, [("one", audio, script)])["one"]

    def render_many(self, avatar_id: str, jobs: list[tuple[str, Media, str]], on_done=None) -> dict[str, Media]:
        """All clips go to ONE class instance (max_containers=1), spawned at once, so a single warm container works
        through them back to back: one cold start for the batch. Billed time ~= wall time from first spawn to last result."""
        if not jobs:
            return {}
        # the Modal monthly budget (ledger for this calendar month) is checked before anything is sent
        self.require_modal_budget(self.estimate_usd([a.duration_s for _, a, _ in jobs]), f"modal_presenter x{len(jobs)} clips")
        import modal
        for _, audio, _ in jobs:
            if audio.mime != "audio/wav":
                raise ValueError("modal_presenter needs WAV voice tracks (use a real voice plug-in, e.g. kokoro)")
        eng = ENGINES[self.engine()]
        app_name, _gpu = target(eng, self.device())
        gpu, cores, mem = self._resources()
        bud = self.budget()
        allowed = bud.timeout_for_next(bud.left)              # seconds left for the whole batch
        s_per_s, cold = self.speed()
        per_call = int(min(CALL_CAP_S, max(s_per_s * max(a.duration_s for _, a, _ in jobs) * 1.6 + cold, 120)))
        portrait = self.portrait(avatar_id)
        obj = modal.Cls.from_name(app_name, eng["cls"]).with_options(timeout=per_call)()
        t0 = time.time()
        calls = [(key, obj.render.spawn(portrait, audio.data, {"presenter_id": avatar_id, "seed": 7}))
                 for key, audio, _ in jobs]
        out: dict[str, Media] = {}
        arrivals: list[dict] = []
        try:
            for key, call in calls:
                left = t0 + allowed - time.time()
                if left <= 0:
                    raise TimeoutError("Modal batch ran past its budget")
                out[key] = self._media(call.get(timeout=left), avatar_id)
                arrivals.append({"key": key, "at_s": round(time.time() - t0, 1), "footage_s": out[key].duration_s,
                                 "render_s": (out[key].meta.get("timings") or {}).get("render_s")})
                if on_done:
                    on_done(key, out[key])
        except BaseException:
            for key, call in calls:
                if key not in out:
                    try:
                        call.cancel()
                    except Exception:  # noqa: BLE001
                        pass
            raise
        finally:
            wall = time.time() - t0
            bud.spend(wall)
            self._usage.append({"seconds": round(wall, 2), "gpu": gpu, "cores": cores, "mem_gib": mem,
                                "usd": gbudget.call_cost(gpu, wall, cores, mem), "clips": len(jobs), "done": len(out),
                                "footage_s": round(sum(a.duration_s for _, a, _ in jobs), 3), "arrivals": arrivals,
                                "what": f"{app_name}.{eng['cls']}.render x{len(jobs)}"})
        return out

    # ------------------------------------------------------------------ lip-sync score (measurement only)
    def sync_score(self, mp4: bytes) -> dict | None:
        """SyncNet confidence and offset from the SyncEval class (CPU, latentsync-cpu app), on a face crop.
        Never raises: an error comes back as {"error": class name}."""
        try:
            self.require_modal_budget(gbudget.call_cost(None, 120, SYNC_CORES, SYNC_MEM), "SyncNet score")
        except Exception as exc:  # noqa: BLE001 - no budget: no score (measurement only)
            return {"error": type(exc).__name__}
        import modal
        t = time.time()
        try:
            small = face_crop(mp4)
            out = modal.Cls.from_name(SYNC_APP, SYNC_CLS)().score.spawn(small).get(timeout=600)
        except Exception as exc:  # noqa: BLE001
            return {"error": type(exc).__name__}
        finally:
            wall = time.time() - t
            self._usage.append({"seconds": round(wall, 2), "gpu": None, "cores": SYNC_CORES, "mem_gib": SYNC_MEM,
                                "usd": gbudget.call_cost(None, wall, SYNC_CORES, SYNC_MEM), "what": f"{SYNC_APP}.{SYNC_CLS}.score"})
        conf, off = out.get("syncnet_conf"), out.get("av_offset_frames")
        out["pass"] = bool(conf is not None and off is not None and conf >= SYNC_PASS_CONF and abs(off) <= SYNC_MAX_OFFSET)
        return out


def face_crop(mp4: bytes, side_out: int = 320) -> bytes:
    """Square crop around the face (2x the face box), audio kept: makes the SyncNet face tracker ~10x cheaper."""
    import cv2

    from gpu.hk_media import FaceMesh
    with tempfile.TemporaryDirectory() as d:
        src, dst = os.path.join(d, "in.mp4"), os.path.join(d, "out.mp4")
        with open(src, "wb") as fh:
            fh.write(mp4)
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
        with open(dst, "rb") as fh:
            return fh.read()
