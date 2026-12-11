"""Chatterbox (Resemble AI, MIT, 500M) on the CPU. Imported lazily by the `chatterbox` voice plug-in.

Weights: https://huggingface.co/ResembleAI/chatterbox (MIT). The model's own built-in voice (`conds.pt` in that repo,
shipped by the authors) is the only voice used: we never pass a reference clip, so no voice is ever cloned.
Every output carries Resemble AI's PerTh neural watermark (applied inside `generate`, MIT, imperceptible, survives MP3):
we leave it on.
"""
from __future__ import annotations

import os
import threading

SAMPLE_RATE = 24000
REPO_ID = "ResembleAI/chatterbox"
TURBO_REPO_ID = "ResembleAI/chatterbox-turbo"
# only the files the code loads (a plain snapshot_download of the Turbo repo also fetches 1 GB of unused weights)
TURBO_FILES = ["ve.safetensors", "t3_turbo_v1.safetensors", "s3gen_meanflow.safetensors", "conds.pt", "added_tokens.json", "merges.txt",
               "special_tokens_map.json", "tokenizer_config.json", "vocab.json"]
_model = None
_turbo = None
_lock = threading.Lock()


def model():
    global _model
    with _lock:
        if _model is None:
            import torch
            torch.set_num_threads(int(os.environ.get("HOOKYARD_TTS_THREADS") or os.cpu_count() or 2))
            from chatterbox.tts import ChatterboxTTS  # heavy import, only when we really synthesise
            _model = ChatterboxTTS.from_pretrained("cpu")
        return _model


def synthesize(text: str, *, exaggeration: float, cfg_weight: float, temperature: float, seed: int,
               repetition_penalty: float = 1.2, min_p: float = 0.05, top_p: float = 1.0):
    """float32 mono numpy array at SAMPLE_RATE."""
    import torch
    m = model()
    torch.manual_seed(seed)
    wav = m.generate(text, exaggeration=exaggeration, cfg_weight=cfg_weight, temperature=temperature,
                     repetition_penalty=repetition_penalty, min_p=min_p, top_p=top_p)
    return wav.squeeze().detach().cpu().numpy().astype("float32")


REF_TEXT = ("Hi, thanks for stopping by. Here is a quick look at how it works, and why people like it. "
            "It takes about a minute, and you can stop whenever you like.")
_ref_for: str | None = None


def reference_clip(voice: str = "af_heart", cache_dir: str | None = None) -> str:
    """A synthetic reference voice for Chatterbox: about 9 s of Kokoro-82M (Apache-2.0), American woman `voice`.
    Made here, never a real person's recording. Cached as a WAV; returns its path."""
    import hashlib
    import soundfile as sf
    d = cache_dir or os.environ.get("HOOKYARD_VOICE_REF_DIR") or os.path.join(os.path.expanduser("~"), ".cache", "hookyard", "voice-refs")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, f"ref-{voice}-{hashlib.sha1(REF_TEXT.encode()).hexdigest()[:8]}.wav")
    if not os.path.exists(path):
        from plugins.voice import _kokoro_core as k
        import numpy as np
        pipe = k._pipeline(k.VOICE_IDS[voice]["lang"])
        parts = [(r.audio.detach().cpu().numpy() if hasattr(r.audio, "detach") else np.asarray(r.audio)) for r in pipe(REF_TEXT, voice=voice, speed=1.0)
                 if r.audio is not None]
        sf.write(path, np.concatenate(parts).astype("float32"), k.SAMPLE_RATE)
    return path


def use_reference(path: str, exaggeration: float = 0.5) -> None:
    """Condition the (500M) model on the reference clip once; later calls only change exaggeration."""
    global _ref_for
    m = model()
    with _lock:
        if _ref_for != path:
            m.prepare_conditionals(path, exaggeration=exaggeration)
            _ref_for = path


def unload() -> None:
    global _model, _turbo
    import gc
    with _lock:
        _model = _turbo = None
    global _ref_for
    _ref_for = None
    gc.collect()


def turbo_model():
    """Chatterbox-Turbo (350M, MIT): its own built-in voice from the same repo (`conds.pt`), no reference clip."""
    global _turbo
    with _lock:
        if _turbo is None:
            import torch
            torch.set_num_threads(int(os.environ.get("HOOKYARD_TTS_THREADS") or os.cpu_count() or 2))
            from chatterbox.tts_turbo import ChatterboxTurboTTS
            from huggingface_hub import hf_hub_download
            paths = [hf_hub_download(TURBO_REPO_ID, f) for f in TURBO_FILES]
            _turbo = ChatterboxTurboTTS.from_local(os.path.dirname(paths[0]), "cpu")
        return _turbo


def synthesize_turbo(text: str, *, temperature: float, seed: int, top_k: int = 1000, top_p: float = 0.95,
                     repetition_penalty: float = 1.2):
    import torch
    m = turbo_model()
    torch.manual_seed(seed)
    wav = m.generate(text, temperature=temperature, top_k=top_k, top_p=top_p, repetition_penalty=repetition_penalty)
    return wav.squeeze().detach().cpu().numpy().astype("float32")
