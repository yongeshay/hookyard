"""Filesystem storage for tests and offline runs. Files live under HOOKYARD_STORAGE_DIR."""
import os

from hookyard_engine.slots import Storage


class Plugin(Storage):
    name = "stub"

    def _path(self, key: str) -> str:
        root = os.path.realpath(self.settings.storage_dir)
        path = os.path.realpath(os.path.join(root, key))
        if not path.startswith(root + os.sep):
            raise ValueError("storage key escapes the storage root")
        return path

    def put(self, key: str, data: bytes) -> str:
        path = self._path(key)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(data)
        return f"stub://{key}"

    def get(self, key: str) -> bytes:
        with open(self._path(key), "rb") as fh:
            return fh.read()

    def exists(self, key: str) -> bool:
        return os.path.exists(self._path(key))
