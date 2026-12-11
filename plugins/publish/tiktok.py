"""TikTok Content Posting API, Direct Post (FILE_UPLOAD). One account, one 9:16 mp4.

Sequence (all on https://open.tiktokapis.com):
  1. POST /v2/post/publish/creator_info/query/   -> privacy_level_options, max duration (required before a direct post)
  2. POST /v2/post/publish/video/init/           -> publish_id, upload_url (valid 1 hour)
  3. PUT  <upload_url>  (Content-Range, one request per chunk)
  4. POST /v2/post/publish/status/fetch/         -> PROCESSING_UPLOAD | PUBLISH_COMPLETE | FAILED
Scope: video.publish. AI disclosure field: post_info.is_aigc = true. Unaudited clients can only post SELF_ONLY; this
adapter forces private for an account not marked audited and maps TikTok's own refusal to the state needs_audit.
"""
from __future__ import annotations

from hookyard_engine.platforms.errors import PlatformError, REJECTED
from hookyard_engine.platforms.guard import require_disclosure
from hookyard_engine.platforms.http import FileBody, HttpRequest
from hookyard_engine.platforms.publisher import PlatformPublisher, PostRequest, PostResult
from hookyard_engine.platforms.ratelimit import DAY, Rule

API = "https://open.tiktokapis.com"
PRIVACY = {"private": "SELF_ONLY", "friends": "MUTUAL_FOLLOW_FRIENDS", "public": "PUBLIC_TO_EVERYONE"}
CHUNK = 10 * 1024 * 1024        # 5 MB to 64 MB per chunk; the last chunk may be up to 128 MB (from memory, verify)
TITLE_MAX = 2200
POLLS, POLL_EVERY_S = 6, 5.0
TIKTOK_DAILY_POSTS = 15         # "typically around 15 posts per day per creator account" (content-sharing-guidelines)


def chunk_plan(size: int, chunk: int = CHUNK) -> list[tuple[int, int]]:
    """Inclusive byte ranges. Under one chunk: a single request. Otherwise floor(size/chunk) chunks and the last one
    absorbs the remainder (TikTok's rule: the final chunk may be larger)."""
    if size <= chunk:
        return [(0, size - 1)]
    n = size // chunk
    return [(i * chunk, (i + 1) * chunk - 1 if i < n - 1 else size - 1) for i in range(n)]


class Plugin(PlatformPublisher):
    name = "tiktok"
    provider = "tiktok"
    platform = "tiktok"
    CREATING_STEPS = frozenset({"init"})

    def rate_buckets(self, row):
        return [(f"tiktok:{row['account_id']}:post", [Rule("tiktok_posts_24h", DAY, TIKTOK_DAILY_POSTS)])]

    def build_payload(self, req: PostRequest) -> dict:
        ai = require_disclosure(is_ai_presenter=req.ai_presenter, ai_disclosed=req.ai_label, where="tiktok")
        title = req.caption[:TITLE_MAX]
        return {"_ai_disclosure": {"field": "post_info.is_aigc", "value": ai},
                "post_info": {"title": title, "privacy_level": PRIVACY[req.privacy], "disable_duet": False,
                              "disable_comment": False, "disable_stitch": False, "video_cover_timestamp_ms": 1000,
                              "brand_content_toggle": False, "brand_organic_toggle": False, "is_aigc": ai}}

    def execute(self, req: PostRequest, payload: dict, sender) -> PostResult:
        post_info = dict(payload["post_info"])
        if req.resume_id:   # a previous attempt already started the upload: only ask for its status
            return self._poll(req, sender, req.resume_id, post_info["privacy_level"])
        info = sender.call(
            HttpRequest("creator_info", "POST", f"{API}/v2/post/publish/creator_info/query/",
                        headers={"Content-Type": "application/json; charset=UTF-8"}, json={}),
            sandbox_json={"data": {"privacy_level_options": ["SELF_ONLY", "PUBLIC_TO_EVERYONE"],
                                   "max_video_post_duration_sec": 600}, "error": {"code": "ok"}})
        options = ((info.json or {}).get("data") or {}).get("privacy_level_options") or []
        if post_info["privacy_level"] not in options:
            raise PlatformError(REJECTED, "privacy_level_option_mismatch",
                                f"{post_info['privacy_level']} not offered by creator_info ({options})")
        chunks = chunk_plan(req.size_bytes)
        chunk_size = chunks[0][1] - chunks[0][0] + 1 if len(chunks) > 1 else req.size_bytes
        init = sender.call(
            HttpRequest("init", "POST", f"{API}/v2/post/publish/video/init/",
                        headers={"Content-Type": "application/json; charset=UTF-8"},
                        json={"post_info": post_info,
                              "source_info": {"source": "FILE_UPLOAD", "video_size": req.size_bytes,
                                              "chunk_size": chunk_size, "total_chunk_count": len(chunks)}}),
            sandbox_json={"data": {"publish_id": "<publish_id from init>", "upload_url": "<upload_url from init>"},
                          "error": {"code": "ok"}})
        data = (init.json or {}).get("data") or {}
        publish_id, upload_url = data.get("publish_id"), data.get("upload_url")
        if publish_id and not init.sandbox:
            req.save_id(publish_id)   # a later attempt polls this id instead of starting a second upload
        for i, (a, b) in enumerate(chunks, 1):
            sender.call(HttpRequest(
                f"upload_chunk_{i}_of_{len(chunks)}", "PUT", upload_url or "<upload_url from init>",
                headers={"Content-Type": "video/mp4", "Content-Length": str(b - a + 1),
                         "Content-Range": f"bytes {a}-{b}/{req.size_bytes}"},
                file=FileBody(req.video_uri, a, b, req.size_bytes), auth="none"))
        return self._poll(req, sender, publish_id, post_info["privacy_level"])

    def _poll(self, req, sender, publish_id, privacy_level) -> PostResult:
        status, fail = "", ""
        for _ in range(POLLS):
            r = sender.call(HttpRequest("status", "POST", f"{API}/v2/post/publish/status/fetch/",
                                        headers={"Content-Type": "application/json; charset=UTF-8"},
                                        json={"publish_id": publish_id}),
                            sandbox_json={"data": {"status": "PUBLISH_COMPLETE"}, "error": {"code": "ok"}})
            data = (r.json or {}).get("data") or {}
            status, fail = data.get("status", ""), data.get("fail_reason", "")
            if r.sandbox or status in ("PUBLISH_COMPLETE", "FAILED"):
                break
            req.sleep(POLL_EVERY_S)
        if status == "FAILED":
            raise PlatformError(REJECTED, fail or "publish_failed", "TikTok reported the post FAILED")
        privacy = {v: k for k, v in PRIVACY.items()}.get(privacy_level, "private")
        issue = "needs_audit" if privacy == "private" and not req.account.get("audited") else None
        # not complete yet: the post stays 'publishing' with its publish_id and is polled again later
        if status not in ("PUBLISH_COMPLETE", "") and not getattr(r, "sandbox", False):
            raise PlatformError(None, "still_processing", f"status {status}", retry_after_s=POLL_EVERY_S)
        return PostResult(publish_id, privacy, issue, {"status": status})

    def reconcile_status(self, req, payload, sender):
        """TikTok reports the status of a publish_id: complete -> posted, FAILED -> rejected, else still processing."""
        return self._poll(req, sender, req.resume_id, payload["post_info"]["privacy_level"])

    def _publish_live(self, video_uri, platform, caption, ai_label):
        raise PlatformError(REJECTED, "use_publish_post", "live posting goes through publish_post with an approval")
