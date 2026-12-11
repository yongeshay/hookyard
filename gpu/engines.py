"""Talking-presenter engines on Modal (pure data, no modal import). The bake-off measures each one."""

ENGINES = {
    "musetalk": {"app": "hookyard-musetalk", "cls": "MuseTalk", "gpu": "T4", "module": "gpu.app_musetalk",
                 "licence": "MIT (code and weights)"},
    "latentsync": {"app": "hookyard-latentsync", "cls": "LatentSync", "gpu": "T4", "module": "gpu.app_latentsync",
                   "licence": "Apache-2.0 code, CreativeML OpenRAIL++-M weights"},
    "echomimic": {"app": "hookyard-echomimic", "cls": "EchoMimic", "gpu": "T4", "module": "gpu.app_echomimic",
                  "licence": "Apache-2.0 (code and weights)"},
}
FACES = {"app": "hookyard-faces", "cls": "Faces", "gpu": "T4", "module": "gpu.app_faces",
         "licence": "CreativeML OpenRAIL++-M (SDXL base 1.0)"}
OTHER_APPS = {"voice": "gpu.app_voice", "storage": "gpu.app_storage"}
CPU_CAPABLE = {"faces", "musetalk", "latentsync"}  # have a HOOKYARD_DEVICE=cpu variant (app name + "-cpu")


def target(spec: dict, device: str) -> tuple[str, str | None]:
    """(Modal app name, GPU type or None) for an engine spec on device "t4" or "cpu"."""
    if device == "cpu":
        return spec["app"] + "-cpu", None
    return spec["app"], spec["gpu"]

# Default engine for the modal_presenter avatar plug-in (HOOKYARD_AVATAR_ENGINE overrides). Set from the bake-off.
DEFAULT_ENGINE = "musetalk"
