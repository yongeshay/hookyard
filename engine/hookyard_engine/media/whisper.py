"""Word timings from whisper.cpp. Needs the whisper-cli binary and a ggml model (see render/README.md)."""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

from .ffmpeg import MediaError, ToolMissing, ffmpeg, run
from .timeline import Word

NOISE_TOKENS = {"[BLANK_AUDIO]", "[_BEG_]", "[MUSIC]", "(music)", "[Music]"}


def find_whisper() -> tuple[str, str]:
    cli = os.environ.get("HOOKYARD_WHISPER_CLI") or shutil.which("whisper-cli")
    model = os.environ.get("HOOKYARD_WHISPER_MODEL")
    if not cli or not Path(cli).exists():
        raise ToolMissing("whisper-cli not found: set HOOKYARD_WHISPER_CLI")
    if not model or not Path(model).exists():
        raise ToolMissing("whisper model not found: set HOOKYARD_WHISPER_MODEL")
    return cli, model


def transcribe(audio: str | Path, workdir: str | Path, *, prompt: str = "", threads: int = 2) -> list[Word]:
    """Recognised words with times in seconds. `prompt` (the script text) steers spelling and vocabulary."""
    cli, model = find_whisper()
    work = Path(workdir)
    work.mkdir(parents=True, exist_ok=True)
    wav = work / (Path(audio).stem + ".16k.wav")
    ffmpeg("-i", audio, "-vn", "-ar", 16000, "-ac", 1, "-c:a", "pcm_s16le", wav)
    out = work / (Path(audio).stem + ".whisper")
    cmd = [cli, "-m", model, "-f", wav, "-ojf", "-of", out, "-ml", 1, "-sow", "-np", "-t", threads, "-l", "en"]
    if prompt:
        cmd += ["--prompt", prompt]
    run(cmd, timeout=600)
    try:
        data = json.loads(Path(str(out) + ".json").read_text())
    except (OSError, ValueError) as exc:
        raise MediaError("whisper wrote no readable json") from exc
    words = []
    for seg in data.get("transcription", []):
        text = seg.get("text", "").strip()
        if not text or text in NOISE_TOKENS or (text.startswith("[") and text.endswith("]")):
            continue
        off = seg["offsets"]
        words.append(Word(text, off["from"] / 1000, off["to"] / 1000))
    return words
