"""Quality gates for a finished video. Pure: takes measurements (see edit.measure_video), returns a verdict.

A video that fails any gate is rejected and remade once with the adjustments from `retry_adjustments`.
"""
from __future__ import annotations

LIMITS = {
    "min_s": 20.0, "max_s": 32.0, "width": 1080, "height": 1920, "fps": 30.0,
    "min_coverage": 0.90, "max_peak_db": -1.0, "min_mean_db": -40.0, "lufs_lo": -19.0, "lufs_hi": -13.0,
    "min_bytes": 150_000, "max_bytes": 40_000_000,
}


def _g(ok: bool, value, limit, note: str = "") -> dict:
    return {"ok": bool(ok), "value": value, "limit": limit, **({"note": note} if note else {})}


def evaluate(m: dict, limits: dict | None = None) -> dict:
    """m keys: probe{ok,duration_s,width,height,fps,has_audio,size_bytes}, decodes{ok,error}, audio{peak_db,clipped,mean_db,lufs},
    captions{coverage,in_safe,words_heard}, label{required,present,clear_of_captions}."""
    L = {**LIMITS, **(limits or {})}
    p, a, c, lab = m.get("probe", {}), m.get("audio", {}), m.get("captions", {}), m.get("label", {})
    g: dict[str, dict] = {}
    g["file_ok"] = _g(p.get("ok") and m.get("decodes", {}).get("ok"), "ok" if p.get("ok") and m.get("decodes", {}).get("ok") else
                      (m.get("decodes", {}).get("error") or p.get("error") or "unreadable"), "ffprobe and a full decode succeed")
    d = float(p.get("duration_s") or 0)
    g["duration"] = _g(L["min_s"] <= d <= L["max_s"], round(d, 2), [L["min_s"], L["max_s"]])
    g["resolution_fps"] = _g(p.get("width") == L["width"] and p.get("height") == L["height"] and abs(float(p.get("fps") or 0) - L["fps"]) < 0.01
                             and p.get("fps_constant", True),
                             f"{p.get('width')}x{p.get('height')}@{round(float(p.get('fps') or 0), 2)}", f"{L['width']}x{L['height']}@{L['fps']:g}, constant")
    present = bool(p.get("has_audio")) and a.get("mean_db") is not None and a["mean_db"] > L["min_mean_db"]
    g["audio_present"] = _g(present, a.get("mean_db"), f"stream present and mean level above {L['min_mean_db']} dBFS")
    peak = a.get("peak_db")
    g["audio_not_clipping"] = _g(peak is not None and peak <= L["max_peak_db"] and not a.get("clipped"), peak,
                                 f"peak at or below {L['max_peak_db']} dBFS, 0 clipped samples")
    lufs = a.get("lufs")
    g["loudness"] = _g(lufs is not None and L["lufs_lo"] <= lufs <= L["lufs_hi"], lufs, [L["lufs_lo"], L["lufs_hi"]])
    cov = c.get("coverage")
    g["captions_coverage"] = _g(cov is not None and cov >= L["min_coverage"], None if cov is None else round(cov, 3), L["min_coverage"])
    g["captions_in_safe_area"] = _g(bool(c.get("in_safe")), c.get("bbox"), "top 12% and bottom 20% clear")
    g["captions_clear_of_product"] = _g(bool(c.get("clear_of_product", True)), c.get("product_overlaps", []),
                                        "no caption on top of a product picture (cutaway or picture-in-picture)")
    ok_label = (not lab.get("required", True)) or (bool(lab.get("present")) and bool(lab.get("clear_of_captions", True)))
    g["ai_label"] = _g(ok_label, bool(lab.get("present")), "burned in and clear of captions when required")
    n = m.get("notices") or {}
    if n.get("required"):
        g["notices"] = _g(bool(n.get("ok")), n.get("problems") or "ok",
                          "spec-test label and required disclaimer drawn, inside the safe area, clear of captions and label")
    size = int(p.get("size_bytes") or 0)
    g["file_size"] = _g(L["min_bytes"] <= size <= L["max_bytes"], size, [L["min_bytes"], L["max_bytes"]])
    failed = [k for k, v in g.items() if not v["ok"]]
    return {"ok": not failed, "failed": failed, "gates": g}


def retry_adjustments(report: dict) -> dict:
    """What to change for the single retry, by failed gate. Keys are read by edit.build_base."""
    f = set(report.get("failed", []))
    adj: dict = {}
    if "duration" in f:
        v = report["gates"]["duration"]["value"]
        if v > LIMITS["max_s"]:
            adj.update(max_gap=0.22, keep_gap=0.10, tempo=1.05)
        else:
            adj.update(max_gap=0.60, keep_gap=0.35)
    if "audio_not_clipping" in f or "loudness" in f:
        adj["headroom_db"] = 3.0
    if "captions_in_safe_area" in f or "captions_clear_of_product" in f or "notices" in f:
        adj["caption_width"] = 0.80
    if "captions_coverage" in f:
        adj["asr_retry"] = True
    return adj
