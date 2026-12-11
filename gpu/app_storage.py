"""Read-only file server for the `modal_volume` storage plug-in.

Deploy: modal deploy -m gpu.app_storage   (prints the URL; the deploy workflow records it on ci-status)

GET <url>/f/<token>[.<ext>] serves /data/blobs/<token> from the hookyard-data Volume. Tokens are 32 random
url-safe characters (about 190 bits) chosen by the plug-in at upload time, so a file can only be fetched by
someone who was given its link. There is no listing, no upload, no delete over HTTP.

Misses are cheap (acceptance fix 6): a Volume reload, the only expensive step, happens at most once per
RELOAD_MIN_INTERVAL_S per container, never for a token that missed in the last NEGATIVE_TTL_S, and never once
MAX_RELOADS_PER_HOUR is reached; every other miss is a 404 from memory. A random-token flood therefore costs only the
per-request CPU time (a few milliseconds each, on at most max_containers=2 small containers), not a reload each.

Limits (see docs/PROGRESS.md): anyone holding a link can fetch that file (no login, no expiry); a cold start
adds a second or two to the first request; each request still costs a few CPU-milliseconds on Modal; Modal's
Starter plan limits web endpoints; a file written moments ago can 404 for up to RELOAD_MIN_INTERVAL_S.
"""
from __future__ import annotations

import modal

from gpu import hk_modal as hk
from gpu.miss_cache import MissCache

APP_NAME = "hookyard-storage"
TOKEN_RE = r"^[A-Za-z0-9_-]{32}$"
MIME = {"mp4": "video/mp4", "png": "image/png", "jpg": "image/jpeg", "wav": "audio/wav", "json": "application/json",
        "webm": "video/webm", "mp3": "audio/mpeg"}

image = hk.with_shared(modal.Image.debian_slim(python_version="3.11").pip_install("fastapi[standard]==0.115.6"))
app = modal.App(APP_NAME, image=image)


@app.function(cpu=0.25, memory=256, timeout=60, scaledown_window=hk.SCALEDOWN, max_containers=2,
              volumes={hk.DATA_DIR: hk.DATA})
@modal.asgi_app(label="hookyard-files")
def files():
    import os
    import re

    from fastapi import FastAPI, HTTPException
    from fastapi.responses import FileResponse, PlainTextResponse

    api = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    token_re = re.compile(TOKEN_RE)

    misses = MissCache()

    @api.get("/f/{name}")
    def get_file(name: str):
        token, _, ext = name.partition(".")
        if not token_re.match(token) or (ext and ext not in MIME):
            raise HTTPException(status_code=404)
        path = os.path.join(hk.DATA_DIR, "blobs", token)
        if not os.path.isfile(path):
            if misses.should_reload(token):
                hk.DATA.reload()
            if not os.path.isfile(path):
                misses.remember(token)
                raise HTTPException(status_code=404)
        return FileResponse(path, media_type=MIME.get(ext, "application/octet-stream"),
                            headers={"Cache-Control": "private, max-age=3600", "X-Robots-Tag": "noindex"})

    @api.get("/healthz")
    def health():
        return PlainTextResponse("ok")

    return api
