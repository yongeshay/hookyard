"""Qwen3-TTS-12Hz-0.6B-CustomVoice (Alibaba Qwen, Apache-2.0) on the CPU. Imported lazily by the `qwen3tts` plug-in.

Weights: https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice (Apache-2.0). Only the model's nine built-in
speakers are used; no reference clip, nothing is cloned. The 0.6B checkpoint ignores the natural-language `instruct`
field (the library drops it for this size), so expression here comes from the text, the sentence-by-sentence direction and
the sampling temperature.
"""
from __future__ import annotations

import os
import threading

SAMPLE_RATE = 24000
REPO_ID = "Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice"
_model = None
_lock = threading.Lock()


def model():
    global _model
    with _lock:
        if _model is None:
            import torch
            torch.set_num_threads(int(os.environ.get("HOOKYARD_TTS_THREADS") or os.cpu_count() or 2))
            from huggingface_hub import snapshot_download
            from qwen_tts import Qwen3TTSModel  # heavy import, only when we really synthesise
            path = os.environ.get("HOOKYARD_QWEN_PATH") or snapshot_download(REPO_ID)
            _model = Qwen3TTSModel.from_pretrained(path, device_map="cpu", dtype=torch.float32)
        return _model


def synthesize(text: str, speaker: str, *, temperature: float, seed: int, top_k: int = 50, top_p: float = 1.0,
               repetition_penalty: float = 1.05):
    import numpy as np
    import torch
    m = model()
    torch.manual_seed(seed)
    # a sentence that never reaches its stop token would run to the library's default of 8192 codec frames and fill the
    # runner's memory: allow about twice the frames this text needs (12.5 frames a second, about 15 characters a second)
    cap = int(len(text) * 0.83 * 2.0) + 40
    wavs, sr = m.generate_custom_voice(text=text, language="English", speaker=speaker, temperature=temperature,
                                       subtalker_temperature=temperature, top_k=top_k, top_p=top_p,
                                       repetition_penalty=repetition_penalty, do_sample=True, max_new_tokens=cap)
    assert sr == SAMPLE_RATE, sr
    return np.asarray(wavs[0], dtype="float32")


def unload() -> None:
    global _model
    import gc
    with _lock:
        _model = None
    gc.collect()
