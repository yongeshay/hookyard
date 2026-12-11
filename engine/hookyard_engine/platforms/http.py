"""Requests, responses and the two Senders.

An adapter describes each request as an HttpRequest and hands it to a Sender:
- SandboxSender records exactly what would be sent (tokens redacted) and answers with a canned response so the next
  step can be built. It has no transport at all, so it cannot reach a network.
- LiveSender (sandbox off only) adds the token, checks the host against an allow-list, sends through a Transport and
  turns platform errors into PlatformError through the adapter's mapper.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

import time

from .errors import PlatformError, Refusal
from .retry import call_with_retries

ALLOWED_HOST_SUFFIXES = (
    "tiktokapis.com", "tiktokcdn.com", "tiktokcdn-us.com",                 # TikTok API and upload hosts
    "graph.facebook.com", "graph-video.facebook.com", "rupload.facebook.com",   # Meta
    "googleapis.com",                                                        # YouTube
)
REDACT_KEYS = {"authorization", "access_token", "client_secret", "refresh_token", "token"}


@dataclass
class FileBody:
    """A byte range of the video file. Bytes are read only when a live request is sent."""
    uri: str
    start: int
    end: int          # inclusive
    total: int

    @property
    def length(self) -> int:
        return self.end - self.start + 1

    def describe(self) -> dict:
        return {"file": self.uri, "bytes": self.length, "range": f"{self.start}-{self.end}/{self.total}"}


@dataclass
class HttpRequest:
    step: str
    method: str
    url: str
    headers: dict[str, str] = field(default_factory=dict)
    params: dict[str, Any] | None = None
    json: dict | None = None
    form: dict[str, Any] | None = None
    file: FileBody | None = None
    auth: str = "bearer"            # bearer | oauth | none (token placed in the Authorization header)

    def describe(self) -> dict:
        """The recordable form: no token, no file bytes."""
        d: dict[str, Any] = {"step": self.step, "method": self.method, "url": redact_url(self.url),
                             "headers": redact(self.headers)}
        if self.auth != "none":
            d["headers"]["Authorization"] = "<token redacted>"
        if self.params:
            d["params"] = redact(self.params)
        if self.json is not None:
            d["json"] = self.json
        if self.form is not None:
            d["form"] = redact(self.form)
        if self.file is not None:
            d["body"] = self.file.describe()
        return d


@dataclass
class HttpResponse:
    status: int
    json: dict | None = None
    headers: dict[str, str] = field(default_factory=dict)
    sandbox: bool = False


class Transport(Protocol):
    def request(self, method: str, url: str, headers: dict[str, str], params: dict | None, json_body: dict | None,
                form: dict | None, body: bytes | None, timeout: float) -> HttpResponse: ...


def _flat(v) -> str:
    """Graph API form values: nested objects and lists are sent as JSON strings."""
    return json.dumps(v) if isinstance(v, (dict, list)) else str(v).lower() if isinstance(v, bool) else str(v)


def redact(d: dict) -> dict:
    return {k: ("<redacted>" if k.lower() in REDACT_KEYS else v) for k, v in d.items()}


def redact_url(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    q = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
    q = [(k, "<redacted>" if k.lower() in REDACT_KEYS else v) for k, v in q]
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, urllib.parse.urlencode(q, safe="<>"), ""))


class UrllibTransport:
    """Standard-library HTTPS. Only ever constructed by LiveSender users when sandbox is off."""

    def request(self, method, url, headers, params, json_body, form, body, timeout):
        if params:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
        data = body
        headers = dict(headers)
        if json_body is not None:
            data = json.dumps(json_body).encode()
            headers.setdefault("Content-Type", "application/json; charset=UTF-8")
        elif form is not None and body is not None:   # multipart: form fields plus the file as `source`
            boundary = "hk" + uuid.uuid4().hex
            parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{_flat(v)}\r\n'.encode()
                     for k, v in form.items()]
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="source"; filename="video.mp4"\r\n'
                         f'Content-Type: video/mp4\r\n\r\n'.encode() + body + f"\r\n--{boundary}--\r\n".encode())
            data = b"".join(parts)
            headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
        elif form is not None:
            data = urllib.parse.urlencode({k: _flat(v) for k, v in form.items()}).encode()
            headers.setdefault("Content-Type", "application/x-www-form-urlencoded")
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - https only, host allow-listed
                return self._wrap(resp.status, resp.read(), dict(resp.headers))
        except urllib.error.HTTPError as exc:
            return self._wrap(exc.code, exc.read(), dict(exc.headers or {}))
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            raise PlatformError(None, "network_error", type(exc).__name__) from exc

    @staticmethod
    def _wrap(status: int, raw: bytes, headers: dict) -> HttpResponse:
        try:
            body = json.loads(raw.decode() or "null")
        except ValueError:
            body = None
        return HttpResponse(status, body if isinstance(body, dict) else None, headers)


class Sender:
    def call(self, req: HttpRequest, sandbox_json: dict | None = None, sandbox_headers: dict | None = None) -> HttpResponse:
        raise NotImplementedError


class SandboxSender(Sender):
    """Records every request; sends nothing. `sandbox_json` is the canned answer so later steps can be built."""

    def __init__(self):
        self.log: list[dict] = []

    def call(self, req, sandbox_json=None, sandbox_headers=None):
        self.log.append(req.describe())
        return HttpResponse(200, sandbox_json or {}, sandbox_headers or {}, sandbox=True)


class LiveSender(Sender):
    def __init__(self, transport: Transport, token: str | None, mapper: Callable[[int, dict | None, dict | None], PlatformError],
                 file_loader: Callable[[FileBody], bytes] | None = None, timeout: float = 60.0, sandbox: bool = True,
                 attempts: int = 4, sleep: Callable[[float], None] = time.sleep,
                 on_call: Callable[[HttpRequest], None] | None = None):
        if sandbox:
            raise Refusal("LiveSender cannot be built while HOOKYARD_SANDBOX is on")
        self.transport, self.token, self.mapper, self.loader, self.timeout = transport, token, mapper, file_loader, timeout
        self.attempts, self.sleep, self.on_call = attempts, sleep, on_call
        self.log: list[dict] = []

    def call(self, req, sandbox_json=None, sandbox_headers=None):
        """One request, retried with backoff on transient errors (each step alone, never the whole sequence)."""
        return call_with_retries(lambda: self._once(req), attempts=self.attempts, sleep=self.sleep)

    def _once(self, req):
        parts = urllib.parse.urlsplit(req.url)
        host = (parts.hostname or "").lower()
        if parts.scheme != "https" or not any(host == s or host.endswith("." + s) for s in ALLOWED_HOST_SUFFIXES):
            raise Refusal(f"host {host!r} is not on the allow-list for platform calls")
        headers = dict(req.headers)
        if req.auth == "bearer" and self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        elif req.auth == "oauth" and self.token:
            headers["Authorization"] = f"OAuth {self.token}"
        body = None
        if req.file is not None:
            if self.loader is None:
                raise Refusal("no file loader for an upload step")
            body = self.loader(req.file)
            if len(body) != req.file.length:
                raise Refusal(f"file loader returned {len(body)} bytes, expected {req.file.length}")
        self.log.append(req.describe())
        if self.on_call is not None:   # heartbeat + "a request that can create the post was sent" (committed first)
            self.on_call(req)
        resp = self.transport.request(req.method, req.url, headers, req.params, req.json, req.form, body, self.timeout)
        if resp.status >= 400 or _body_error(resp):
            raise self.mapper(resp.status, resp.json, resp.headers)
        return resp


def _body_error(resp: HttpResponse) -> bool:
    """TikTok answers HTTP 200 with error.code 'ok' on success; any other code in a 200 body is an error."""
    err = (resp.json or {}).get("error")
    return isinstance(err, dict) and err.get("code") not in (None, "", "ok") and "message" in err and "type" not in err
