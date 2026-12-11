"""Storage on the Modal Volume `hookyard-data`, served read-only by gpu/app_storage.py. HOOKYARD_STORAGE=modal_volume.

- put(key, bytes): writes /blobs/<token> (token = 32 random url-safe chars) and an index file /keys/<key>
  holding the token. Re-putting a key keeps its token, so links stay stable.
- get/exists: read through the Modal client (no compute is started for reads or writes).
- URI: `<HOOKYARD_STORAGE_URL>/f/<token>.<ext>` when the endpoint URL is configured (the dashboard can show the
  file directly), else `modal-volume://hookyard-data/blobs/<token>`.
Needs the modal client and MODAL_TOKEN_ID / MODAL_TOKEN_SECRET, so it runs inside GitHub Actions.
"""
from __future__ import annotations

import io
import os
import re
import secrets

from hookyard_engine.slots import Storage

VOLUME = "hookyard-data"
TOKEN_URI_RE = re.compile(r"/(?:f|blobs)/([A-Za-z0-9_-]{32})(?:\.[a-z0-9]{1,5})?$")
KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,250}$")


class Plugin(Storage):
    name = "modal_volume"
    _vol = None  # tests inject a fake with read_file / batch_upload

    def _volume(self):
        if self._vol is None:
            import modal
            self._vol = modal.Volume.from_name(VOLUME, create_if_missing=True)
        return self._vol

    @staticmethod
    def _check(key: str) -> str:
        if not KEY_RE.match(key) or ".." in key.split("/") or "//" in key:
            raise ValueError(f"bad storage key {key!r}")
        return key

    def _read(self, path: str) -> bytes | None:
        try:
            return b"".join(self._volume().read_file(path))
        except Exception as exc:  # noqa: BLE001 - modal raises NotFoundError / FileNotFoundError by version
            if type(exc).__name__ in {"NotFoundError", "FileNotFoundError"} or isinstance(exc, FileNotFoundError):
                return None
            raise

    def _token(self, key: str) -> str | None:
        raw = self._read(f"/keys/{key}")
        return raw.decode().strip() if raw else None

    def uri_for(self, key: str, token: str) -> str:
        ext = os.path.splitext(key)[1].lstrip(".").lower()
        base = (os.environ.get("HOOKYARD_STORAGE_URL") or "").rstrip("/")
        if base:
            return f"{base}/f/{token}" + (f".{ext}" if ext else "")
        return f"modal-volume://{VOLUME}/blobs/{token}"

    def put(self, key: str, data: bytes) -> str:
        key = self._check(key)
        token = self._token(key) or secrets.token_urlsafe(24)
        with self._volume().batch_upload(force=True) as batch:
            batch.put_file(io.BytesIO(data), f"/blobs/{token}")
            batch.put_file(io.BytesIO(token.encode()), f"/keys/{key}")
        return self.uri_for(key, token)

    def get(self, key: str) -> bytes:
        token = self._token(self._check(key))
        data = self._read(f"/blobs/{token}") if token else None
        if data is None:
            raise FileNotFoundError(key)
        return data

    def read_uri(self, uri: str) -> bytes:
        """URIs from put() carry the blob token (https://.../f/<token>.<ext> or modal-volume://.../blobs/<token>):
        read the blob directly. Anything else is treated as a key."""
        m = TOKEN_URI_RE.search(uri or "")
        if m and ("://" in uri):
            data = self._read(f"/blobs/{m.group(1)}")
            if data is None:
                raise FileNotFoundError(uri)
            return data
        return self.get(uri)

    def exists(self, key: str) -> bool:
        return self._token(self._check(key)) is not None
