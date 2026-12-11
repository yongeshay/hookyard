"""Base class for the organic publish adapters (tiktok, instagram, youtube).

`publish_post` is the one door. In this order it:
 1. requires an approved `post_batch` approval for the post's video (hard precondition, before anything else);
 2. requires AI disclosure for an AI-presenter video;
 3. atomically claims the post row (a post can never be published twice);
 4. reserves a slot in the per-account rolling rate limiter and the organic daily cap;
 5. reads the token (live only) and runs the adapter's request sequence through a Sender:
    sandbox on -> SandboxSender records exactly what would be sent and nothing else happens;
    sandbox off -> LiveSender, with retry/backoff on transient errors;
 6. writes the outcome on the post row, mapping platform errors to needs_audit / rate_limited / auth_expired / rejected.

Live sends never happen inside a database transaction (acceptance fix 3). The claim (`publishing`, a fresh idempotency
token, a heartbeat) is committed before the first request; the platform id is committed the moment it exists; every
request refreshes the heartbeat (visibility timeout, HOOKYARD_PUBLISH_VISIBILITY_S, default 120 s). A post found in
`publishing` with a stale heartbeat is never sent again: it is reconciled (the adapter asks the platform for the status
of the stored id) or, when the platform cannot be asked, set to `needs_check` for the owner. A post that never sent a
request that can create it (`create_sent_at` is null and no platform id) is simply queued again.
"""
from __future__ import annotations

import os
import time
import uuid
from abc import abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable

import psycopg
from psycopg.types.json import Jsonb

from .. import clock
from ..slots import Publish
from . import guard
from .credentials import Credentials, get_credentials
from .errors import (AUTH_EXPIRED, DuplicatePost, NotConnected, OrganicRuleViolation, PlatformError, RateLimited,
                     Refusal, MAPPERS)
from .http import FileBody, HttpRequest, LiveSender, SandboxSender, Sender, Transport, UrllibTransport
from .ratelimit import DAY, RateLimiter, Rule

DEFAULT_ORGANIC_CAP = 3          # posts per account per day, conservative; override per account or HOOKYARD_ORGANIC_DAILY_CAP
MAX_POST_ATTEMPTS = 5
STALE_PUBLISHING_S = 600       # sandbox only: a stale sandbox claim may be re-recorded (nothing is ever sent there)
VISIBILITY_TIMEOUT_S = float(os.environ.get("HOOKYARD_PUBLISH_VISIBILITY_S") or 120)
NEEDS_CHECK = "needs_check"
PLACEHOLDER_SIZE = 5_000_000
CLAIMABLE = ("awaiting_approval", "queued", "rate_limited")


def organic_cap(account: dict) -> int:
    if account.get("organic_daily_cap") is not None:
        return int(account["organic_daily_cap"])
    try:
        return max(0, int(os.environ.get("HOOKYARD_ORGANIC_DAILY_CAP", DEFAULT_ORGANIC_CAP)))
    except ValueError:
        return DEFAULT_ORGANIC_CAP


@dataclass
class PostRequest:
    post_id: int
    profile_id: int
    platform: str
    account: dict
    video_id: int
    variant_id: int
    variant_label: str
    video_uri: str
    size_bytes: int
    size_is_placeholder: bool
    duration_s: float | None
    caption: str
    ai_presenter: bool
    ai_label: bool
    privacy: str                      # private | friends | public (after the audit rule)
    approval_id: int
    resume_id: str | None = None      # platform id of an upload already started
    save_id: Callable[[str], None] = lambda _id: None   # persist the platform id as soon as it exists
    sleep: Callable[[float], None] = time.sleep         # injectable so tests never wait


@dataclass
class PostResult:
    external_id: str | None
    privacy: str
    issue: str | None = None
    detail: dict = field(default_factory=dict)


@dataclass
class PostOutcome:
    post_id: int
    state: str
    external_id: str | None = None
    issue: str | None = None
    error_code: str | None = None
    retry_at: datetime | None = None
    recorded: list[dict] = field(default_factory=list)


class PlatformPublisher(Publish):
    """Subclasses set `provider`, `platform` and implement the four hooks below."""
    provider = ""
    platform = ""
    CREATING_STEPS: frozenset = frozenset()   # request steps after which the post may exist on the platform

    # ---- hooks -----------------------------------------------------------------------------------------------
    @abstractmethod
    def rate_buckets(self, account: dict) -> list[tuple[str, list[Rule]]]:
        """[(bucket, rules)] besides the organic cap."""

    @abstractmethod
    def build_payload(self, req: PostRequest) -> dict:
        """Pure: the post's JSON fields. Must set the platform's AI disclosure and refuse without it."""

    @abstractmethod
    def execute(self, req: PostRequest, payload: dict, sender: Sender) -> PostResult:
        """Run the request sequence through `sender`."""

    @abstractmethod
    def _publish_live(self, video_uri: str, platform: str, caption: str, ai_label: bool) -> dict: ...

    def reconcile_status(self, req: PostRequest, payload: dict, sender: Sender) -> PostResult | None:
        """Ask the platform what became of the post whose platform id is `req.resume_id`. PostResult = it is posted;
        None = the platform cannot tell (the owner must check); PlatformError = a definite failure or still processing."""
        return None

    # ---- legacy slot method: sandbox records as before; live needs publish_post ---------------------------------
    def publish(self, video_uri, platform, caption, ai_label=True):
        if self.settings.sandbox:
            return super().publish(video_uri, platform, caption, ai_label)
        raise Refusal("use publish_post(conn, post_id, approval_id=...): live posting needs an approval row")

    # ---- the door ---------------------------------------------------------------------------------------------
    def publish_post(self, conn: psycopg.Connection, post_id: int, *, approval_id: int | None,
                     now: datetime | None = None, transport: Transport | None = None,
                     credentials: Credentials | None = None, file_loader: Callable[[FileBody], bytes] | None = None,
                     sleep: Callable[[float], None] = time.sleep, retries: int = 4,
                     on_beat: Callable[[str], None] | None = None) -> PostOutcome:
        now = clock.to_utc(now or clock.now())
        row = self._load(conn, post_id)
        live = not self.settings.sandbox
        guard.require_approval(conn, approval_id, guard.POST_KIND, row["profile_id"], row["video_id"], live=live)
        privacy = self._effective_privacy(row)
        req = self._request(row, approval_id, privacy)
        # disclosure first: building the payload refuses an AI-presenter video without it
        payload = self.build_payload(req)
        if live:
            return self._door_live(conn, row, req, payload, approval_id, now, transport, credentials, file_loader,
                                   sleep, retries, on_beat)
        row = self._claim(conn, post_id, approval_id, now)
        req.resume_id = row.get("external_id")
        req.sleep = sleep
        limiter = RateLimiter(conn, sandbox=True)
        buckets = self._all_buckets(row)
        try:
            self._reserve(limiter, buckets, now, post_id)
        except RateLimited as exc:
            return self._finish(conn, post_id, state="rate_limited", issue="rate_limited", code="rate_limited_local",
                                detail=str(exc), retry_at=exc.retry_at, now=now)
        sender: Sender = SandboxSender()
        result = self.execute(req, payload, sender)
        self.recorder.record(self.slot, self.name, "publish", {
            "post_id": post_id, "platform": self.platform, "account": row["handle"], "video_id": req.video_id,
            "variant": req.variant_label, "caption": req.caption, "privacy": result.privacy,
            "ai_disclosure": payload.get("_ai_disclosure"), "approval_id": approval_id,
            "size_is_placeholder": req.size_is_placeholder, "requests": sender.log})
        return self._finish(conn, post_id, state="sandboxed", privacy=result.privacy, recorded=sender.log,
                            now=now, external_id=None)

    # ---- live: claim committed first, reconcile instead of resending ---------------------------------------------
    @staticmethod
    def _require_no_transaction(conn) -> None:
        if not conn.autocommit or conn.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
            raise Refusal("a live send must not run inside a database transaction: the publishing claim has to be "
                          "committed before the platform is called")

    def _heartbeat_fresh(self, conn, post_id: int) -> bool:
        return bool(conn.execute(
            "select heartbeat_at is not null and heartbeat_at > clock_timestamp() - make_interval(secs => %s) as fresh "
            "from posts where id=%s", (VISIBILITY_TIMEOUT_S, post_id)).fetchone()["fresh"])

    def _beater(self, conn, post_id: int, token: str, on_beat):
        creating = self.CREATING_STEPS

        def beat(r: HttpRequest) -> None:
            conn.execute("update posts set heartbeat_at = clock_timestamp(), create_sent_at = case when %s "
                         "then coalesce(create_sent_at, clock_timestamp()) else create_sent_at end "
                         "where id=%s and publish_token=%s", (r.step in creating, post_id, token))
            if on_beat:
                on_beat(f"post {post_id}: {r.step}")
        return beat

    def _door_live(self, conn, row, req, payload, approval_id, now, transport, credentials, file_loader, sleep,
                   retries, on_beat) -> PostOutcome:
        self._require_no_transaction(conn)
        post_id = row["id"]
        if row["state"] == "publishing":
            if self._heartbeat_fresh(conn, post_id):
                raise DuplicatePost(f"post {post_id} is being published by another worker (heartbeat is fresh)")
            return self._reconcile(conn, row, req, payload, approval_id, now, transport, credentials, sleep, retries, on_beat)
        if row["state"] == NEEDS_CHECK:
            raise DuplicatePost(f"post {post_id} needs the owner to check the platform before anything is sent again")
        token = uuid.uuid4().hex
        row = self._claim_live(conn, post_id, approval_id, now, token)
        req.resume_id = row.get("external_id")
        req.sleep = sleep
        req.save_id = lambda ext: conn.execute("update posts set external_id=%s where id=%s and publish_token=%s",
                                               (ext, post_id, token))
        limiter = RateLimiter(conn, sandbox=False)
        buckets = self._all_buckets(row)
        try:
            self._reserve(limiter, buckets, now, post_id)
        except RateLimited as exc:
            return self._finish(conn, post_id, state="rate_limited", issue="rate_limited", code="rate_limited_local",
                                detail=str(exc), retry_at=exc.retry_at, now=now)
        try:
            tok = (credentials or get_credentials()).get(self.provider, row["profile_id"], row["account_id"])
            live = LiveSender(transport or UrllibTransport(), tok.access_token, MAPPERS[self.provider],
                              file_loader=file_loader, sandbox=False, attempts=retries, sleep=sleep,
                              on_call=self._beater(conn, post_id, token, on_beat))
            result = self.execute(req, payload, live)
        except NotConnected as exc:
            limiter.release(buckets[0][0], post_id)
            return self._finish(conn, post_id, state=AUTH_EXPIRED, issue=AUTH_EXPIRED, code="not_connected",
                                detail=str(exc), now=now)
        except PlatformError as exc:
            return self._failed(conn, post_id, exc, now, row["attempts"])
        return self._finish(conn, post_id, state="posted", external_id=result.external_id, privacy=result.privacy,
                            issue=result.issue, recorded=live.log, now=now)

    def _reconcile(self, conn, row, req, payload, approval_id, now, transport, credentials, sleep, retries,
                   on_beat) -> PostOutcome:
        """A `publishing` post whose worker went quiet. Never sends the post again."""
        post_id = row["id"]
        token = uuid.uuid4().hex
        got = conn.execute(
            "update posts set publish_token=%s, heartbeat_at=clock_timestamp() where id=%s and state='publishing' "
            "and (heartbeat_at is null or heartbeat_at <= clock_timestamp() - make_interval(secs => %s)) returning *",
            (token, post_id, VISIBILITY_TIMEOUT_S)).fetchone()
        if got is None:
            raise DuplicatePost(f"post {post_id} was taken by another worker")
        ext, sent = got.get("external_id"), got.get("create_sent_at")
        if not ext and sent is None:      # nothing that can create the post was ever sent: safe to queue it again
            return self._finish(conn, post_id, state="queued", issue="requeued", code="interrupted_before_send",
                                detail="the previous attempt stopped before any request that can create the post",
                                now=now)
        if not ext:
            return self._needs_check(conn, post_id, now, "the platform may have accepted the post but returned no id "
                                                          "before the attempt stopped; check the account before resending")
        req.resume_id, req.sleep = ext, sleep
        try:
            tok = (credentials or get_credentials()).get(self.provider, row["profile_id"], row["account_id"])
            live = LiveSender(transport or UrllibTransport(), tok.access_token, MAPPERS[self.provider],
                              sandbox=False, attempts=retries, sleep=sleep,
                              on_call=self._beater(conn, post_id, token, on_beat))
            result = self.reconcile_status(req, payload, live)
        except NotConnected:
            return self._needs_check(conn, post_id, now, "not connected: could not ask the platform for the status")
        except PlatformError as exc:
            if exc.state is None:          # still processing or a transient error: ask again later, never resend
                conn.execute("update posts set heartbeat_at=null, next_attempt_at=%s, issue='reconciling', error_code=%s "
                             "where id=%s and publish_token=%s",
                             (now + timedelta(seconds=exc.retry_after_s or 300), exc.code, post_id, token))
                return PostOutcome(post_id, "publishing", ext, "reconciling", exc.code)
            return self._finish(conn, post_id, state=exc.state, issue=exc.state, code=exc.code, detail=exc.message, now=now)
        if result is None:
            return self._needs_check(conn, post_id, now, f"{self.platform} cannot report the status of {ext}; "
                                                          f"check the account before resending")
        return self._finish(conn, post_id, state="posted", external_id=result.external_id or ext,
                            privacy=result.privacy, issue=result.issue, recorded=live.log, now=now)

    def _needs_check(self, conn, post_id: int, now: datetime, reason: str) -> PostOutcome:
        conn.execute("update posts set check_reason=%s where id=%s", (reason[:500], post_id))
        return self._finish(conn, post_id, state=NEEDS_CHECK, issue=NEEDS_CHECK, code="unknown_outcome", detail=reason,
                            now=now)

    def _claim_live(self, conn, post_id: int, approval_id: int, now: datetime, token: str) -> dict:
        row = conn.execute(
            """update posts set state='publishing', attempts=attempts+1, publishing_since=%s, approval_id=%s,
                      publish_token=%s, heartbeat_at=clock_timestamp(), create_sent_at=null, check_reason=null,
                      issue=null, error_code=null, error_detail=null
               where id=%s and state = any(%s) returning *""",
            (now, approval_id, token, post_id, list(CLAIMABLE))).fetchone()
        if row is None:
            cur = conn.execute("select state from posts where id=%s", (post_id,)).fetchone()
            raise DuplicatePost(f"post {post_id} is {cur['state']}; it cannot be published again")
        return conn.execute("select a.handle, a.organic_daily_cap, a.id as account_id, p.* from posts p "
                            "join platform_accounts a on a.id=p.account_id where p.id=%s", (post_id,)).fetchone()

    # ---- helpers ----------------------------------------------------------------------------------------------
    def _load(self, conn, post_id: int) -> dict:
        row = conn.execute(
            """select p.*, a.handle, a.external_ref, a.audited, a.status as account_status, a.privacy_level,
                      a.organic_daily_cap, a.account_type, a.timezone,
                      v.label as variant_label, v.storage_uri, v.ai_label as variant_ai, v.meta as variant_meta,
                      v.video_id as v_video_id, vd.duration_s
               from posts p
               join variants v on v.id = p.variant_id
               join videos vd on vd.id = v.video_id
               left join platform_accounts a on a.id = p.account_id
               where p.id=%s""", (post_id,)).fetchone()
        if row is None:
            raise Refusal(f"post {post_id} does not exist")
        if row["platform"] != self.platform:
            raise Refusal(f"post {post_id} is for {row['platform']}, this adapter posts to {self.platform}")
        if row["account_id"] is None:
            raise Refusal(f"post {post_id} has no account")
        row["video_id"] = row["video_id"] or row["v_video_id"]
        return row

    def _effective_privacy(self, row: dict) -> str:
        """An unaudited client can only post privately (TikTok, YouTube): force it locally instead of failing remotely."""
        want = row.get("privacy") or row.get("privacy_level") or "private"
        if self.provider in ("tiktok", "youtube") and not row.get("audited"):
            return "private"
        return want if want in ("private", "friends", "public") else "private"

    def _request(self, row: dict, approval_id: int, privacy: str) -> PostRequest:
        size = int((row["variant_meta"] or {}).get("size_bytes") or 0)
        return PostRequest(
            post_id=row["id"], profile_id=row["profile_id"], platform=self.platform,
            account={k: row[k] for k in ("account_id", "handle", "external_ref", "audited", "account_type")},
            video_id=row["video_id"], variant_id=row["variant_id"], variant_label=row["variant_label"],
            video_uri=row["storage_uri"] or "", size_bytes=size or PLACEHOLDER_SIZE, size_is_placeholder=not size,
            duration_s=float(row["duration_s"]) if row["duration_s"] is not None else None,
            caption=row["caption"] or row["variant_label"], ai_presenter=bool(row["variant_ai"]),
            ai_label=bool(row["ai_label"]), privacy=privacy, approval_id=approval_id)

    def _claim(self, conn, post_id: int, approval_id: int, now: datetime) -> dict:
        row = conn.execute(
            """update posts set state='publishing', attempts=attempts+1, publishing_since=%s, approval_id=%s,
                      issue=null, error_code=null, error_detail=null
               where id=%s and (state = any(%s) or (state='publishing' and publishing_since < %s))
               returning *""",
            (now, approval_id, post_id, list(CLAIMABLE), now - timedelta(seconds=STALE_PUBLISHING_S))).fetchone()
        if row is None:
            cur = conn.execute("select state from posts where id=%s", (post_id,)).fetchone()
            raise DuplicatePost(f"post {post_id} is {cur['state']}; it cannot be published again")
        full = conn.execute("select a.handle, a.organic_daily_cap, a.id as account_id, p.* from posts p "
                            "join platform_accounts a on a.id=p.account_id where p.id=%s", (post_id,)).fetchone()
        return full

    def _all_buckets(self, row: dict) -> list[tuple[str, list[Rule]]]:
        """The account's own bucket always carries the organic daily cap next to the platform's rules."""
        own = f"{self.provider}:{row['account_id']}:post"
        buckets: dict[str, list[Rule]] = {own: [Rule("organic_cap", DAY, organic_cap(row))]}
        for bucket, rules in self.rate_buckets(row):
            buckets.setdefault(bucket, []).extend(rules)
        return list(buckets.items())

    @staticmethod
    def _reserve(limiter: RateLimiter, buckets, now, post_id) -> None:
        with limiter.conn.transaction():
            for bucket, rules in buckets:
                limiter.reserve(bucket, rules, 1, now, post_id)

    def _finish(self, conn, post_id: int, *, state: str, now: datetime, issue: str | None = None, code: str | None = None,
                detail: str | None = None, external_id: str | None = None, privacy: str | None = None,
                retry_at: datetime | None = None, recorded: list[dict] | None = None) -> PostOutcome:
        conn.execute(
            """update posts set state=%s, issue=%s, error_code=%s, error_detail=left(%s,500),
                      external_id=coalesce(%s, external_id), privacy=coalesce(%s, privacy),
                      posted_at=case when %s='posted' then %s else posted_at end, next_attempt_at=%s,
                      publishing_since=null, heartbeat_at=null, last_request_log=%s
               where id=%s""",
            (state, issue, code, detail, external_id, privacy, state, now, retry_at,
             Jsonb(recorded) if recorded is not None else None, post_id))
        return PostOutcome(post_id, state, external_id, issue, code, retry_at, recorded or [])

    def _failed(self, conn, post_id: int, exc: PlatformError, now: datetime, attempts: int) -> PostOutcome:
        cur = conn.execute("select external_id, create_sent_at from posts where id=%s", (post_id,)).fetchone()
        # No answer from the platform (network drop, timeout, or the adapter's own "still processing") after a request
        # that can create the post: the platform may already have it. Never send it again blindly. (An HTTP error
        # answer means the platform refused that request; those keep the retry path, which resumes a stored id.)
        if exc.state is None and exc.http_status is None and (cur["create_sent_at"] is not None or cur["external_id"]):
            if cur["external_id"] and type(self).reconcile_status is not PlatformPublisher.reconcile_status:
                conn.execute("update posts set heartbeat_at=null, next_attempt_at=%s, issue='reconciling', error_code=%s, "
                             "error_detail=left(%s,500) where id=%s",
                             (now + timedelta(seconds=exc.retry_after_s or 300), exc.code, exc.message, post_id))
                return PostOutcome(post_id, "publishing", cur["external_id"], "reconciling", exc.code)
            return self._needs_check(conn, post_id, now, f"{exc.code} after a request that can create the post; "
                                                          f"check the account before resending")
        if exc.state is None:   # transient and retries are used up: try again later, give up after MAX_POST_ATTEMPTS
            if attempts >= MAX_POST_ATTEMPTS:
                return self._finish(conn, post_id, state="failed", issue="failed", code=exc.code, detail=exc.message, now=now)
            retry_at = now + timedelta(minutes=15 * attempts)
            return self._finish(conn, post_id, state="queued", issue="retrying", code=exc.code, detail=exc.message,
                                retry_at=retry_at, now=now)
        retry_at = None
        if exc.state == "rate_limited":
            retry_at = now + timedelta(seconds=exc.retry_after_s or 3600)
        return self._finish(conn, post_id, state=exc.state, issue=exc.state, code=exc.code, detail=exc.message,
                            retry_at=retry_at, now=now)
