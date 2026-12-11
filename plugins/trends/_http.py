"""Tiny GET-JSON helper for the official trend APIs. Errors carry the class name or HTTP code only, never a URL
(URLs can carry tokens) and never a response body."""
import json
import urllib.error
import urllib.parse
import urllib.request


class SourceError(Exception):
    pass


def get_json(url: str, params: dict, headers: dict, timeout: float = 30) -> dict:
    full = url + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(full, headers={"Accept": "application/json", **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        raise SourceError(f"HTTP{exc.code}") from None
    except Exception as exc:  # noqa: BLE001
        raise SourceError(type(exc).__name__) from None
