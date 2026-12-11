"""Storage without Modal: files in a local folder; finished videos also go to the repo's `samples` branch.
HOOKYARD_STORAGE=repo_samples.

- Every file lives under HOOKYARD_STORAGE_DIR (one runner, or carried between the jobs of a workflow as an artifact).
  URIs look like `repo-samples://<key>`.
- A finished video or variant (`profiles/<id>/videos/*.mp4`, `profiles/<id>/variants/*.mp4`) is also copied to
  HOOKYARD_SAMPLES_DIR/<HOOKYARD_SAMPLES_FOLDER>/ (for example `real/qoves-spec-test/`), which the workflow pushes to
  the orphan `samples` branch with ci/push_samples.sh. Its `media_key` is `samples:<folder>/<file>` (the branch path),
  and rows get no `media_url` (the dashboard shows "preview unavailable").
- The samples branch refuses files over 8 MB, so put() refuses a finished video over 8,000,000 bytes (encode smaller).
No network, no Modal, no cloud bucket.
"""
from __future__ import annotations

import os
import re
import shutil

from hookyard_engine.slots import Storage

SCHEME = "repo-samples://"
MAX_SAMPLE_BYTES = 8_000_000
FINISHED = re.compile(r"^profiles/\d+/(videos|variants)/([A-Za-z0-9._-]+\.mp4)$")
FOLDER_RE = re.compile(r"^[a-z0-9][a-z0-9_./-]*$")


class TooBigForSamples(ValueError):
    """A finished video over the samples branch's 8 MB per-file limit."""


class Plugin(Storage):
    name = "repo_samples"

    # ------------------------------------------------------------------ paths
    def _root(self) -> str:
        return os.path.realpath(os.environ.get("HOOKYARD_STORAGE_DIR") or self.settings.storage_dir)

    def _path(self, key: str) -> str:
        root = self._root()
        path = os.path.realpath(os.path.join(root, key))
        if not path.startswith(root + os.sep):
            raise ValueError("storage key escapes the storage root")
        return path

    @staticmethod
    def folder() -> str:
        f = (os.environ.get("HOOKYARD_SAMPLES_FOLDER") or "real/unsorted").strip().strip("/")
        if not FOLDER_RE.match(f) or ".." in f:
            raise ValueError(f"bad HOOKYARD_SAMPLES_FOLDER {f!r}")
        return f

    @staticmethod
    def sample_name(key: str) -> str | None:
        """File name on the samples branch for a finished video key, else None."""
        m = FINISHED.match(key)
        if not m:
            return None
        kind, name = m.groups()
        return ("video-" if kind == "videos" else "variant-") + name

    # ------------------------------------------------------------------ Storage
    def put(self, key: str, data: bytes) -> str:
        path = self._path(key)
        name = self.sample_name(key)
        if name and len(data) > MAX_SAMPLE_BYTES:
            raise TooBigForSamples(f"{key}: {len(data)} bytes is over the samples branch's {MAX_SAMPLE_BYTES} byte limit")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(data)
        if name:
            out_dir = os.path.join(os.environ.get("HOOKYARD_SAMPLES_DIR") or os.path.join(self._root(), "_samples"),
                                   self.folder())
            os.makedirs(out_dir, exist_ok=True)
            shutil.copyfile(path, os.path.join(out_dir, name))
        return SCHEME + key

    def get(self, key: str) -> bytes:
        with open(self._path(key), "rb") as fh:
            return fh.read()

    def exists(self, key: str) -> bool:
        return os.path.exists(self._path(key))

    def key_from_uri(self, uri: str) -> str:
        return uri[len(SCHEME):] if uri.startswith(SCHEME) else uri.split("://", 1)[-1]

    def media_key(self, key: str) -> str:
        name = self.sample_name(key)
        return f"samples:{self.folder()}/{name}" if name else key
