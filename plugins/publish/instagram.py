"""Instagram Reels through the Instagram Graph API content publishing (Facebook Login for Business host).

Sequence:
  0. GET  /{ig-user-id}/content_publishing_limit?fields=quota_usage,config
  1. POST /{ig-user-id}/media  media_type=REELS upload_type=resumable caption=... share_to_feed=true -> container id
  2. POST https://rupload.facebook.com/ig-api-upload/{ver}/{container-id}  headers offset, file_size; body = the mp4
  3. GET  /{container-id}?fields=status_code   until FINISHED (the doc advises about once a minute for 5 minutes)
  4. POST /{ig-user-id}/media_publish  creation_id=<container id>
Permissions: instagram_content_publish, instagram_basic, pages_read_engagement. The account must be a professional
(Business or Creator) account. The Graph API has no AI-generated field on this endpoint in the docs read for M6, so the
disclosure is written into the caption (and is already burned into the video by the AI label); see docs/PLATFORMS.md.
"""
from __future__ import annotations

from hookyard_engine.platforms.errors import PlatformError, REJECTED
from hookyard_engine.platforms.guard import require_disclosure
from hookyard_engine.platforms.http import FileBody, HttpRequest
from hookyard_engine.platforms.publisher import PlatformPublisher, PostRequest, PostResult
from hookyard_engine.platforms.ratelimit import DAY, Rule

GRAPH_VERSION = "v24.0"
GRAPH = f"https://graph.facebook.com/{GRAPH_VERSION}"
RUPLOAD = f"https://rupload.facebook.com/ig-api-upload/{GRAPH_VERSION}"
IG_DAILY_POSTS = 50              # Meta pages say 50 and 100; the lower one is used
CAPTION_MAX = 2200
DISCLOSURE_LINE = "AI-generated presenter."
POLLS, POLL_EVERY_S = 5, 60.0


class Plugin(PlatformPublisher):
    name = "instagram"
    provider = "instagram"
    platform = "reels"
    CREATING_STEPS = frozenset({"media_publish"})

    def rate_buckets(self, row):
        return [(f"instagram:{row['account_id']}:post", [Rule("instagram_posts_24h", DAY, IG_DAILY_POSTS)])]

    def build_payload(self, req: PostRequest) -> dict:
        ai = require_disclosure(is_ai_presenter=req.ai_presenter, ai_disclosed=req.ai_label, where="instagram")
        caption = req.caption
        if ai and DISCLOSURE_LINE.lower() not in caption.lower():
            caption = f"{caption[:CAPTION_MAX - len(DISCLOSURE_LINE) - 2].rstrip()}\n\n{DISCLOSURE_LINE}"
        return {"_ai_disclosure": {"field": None, "method": "caption line plus burned-in video label", "value": ai},
                "media": {"media_type": "REELS", "upload_type": "resumable", "caption": caption,
                          "share_to_feed": "true"}}

    def execute(self, req: PostRequest, payload: dict, sender) -> PostResult:
        ig = req.account.get("external_ref") or "<ig-user-id>"
        container = req.resume_id
        if not container:
            sender.call(HttpRequest("quota_check", "GET", f"{GRAPH}/{ig}/content_publishing_limit",
                                    params={"fields": "quota_usage,config"}),
                        sandbox_json={"data": [{"quota_usage": 0, "config": {"quota_total": 100, "quota_duration": 86400}}]})
            created = sender.call(HttpRequest("create_container", "POST", f"{GRAPH}/{ig}/media", form=payload["media"]),
                                  sandbox_json={"id": "<container id>", "uri": f"{RUPLOAD}/<container id>"})
            container = (created.json or {}).get("id")
            if container and not created.sandbox:
                req.save_id(container)
            sender.call(HttpRequest("upload", "POST", f"{RUPLOAD}/{container}",
                                    headers={"offset": "0", "file_size": str(req.size_bytes)},
                                    file=FileBody(req.video_uri, 0, req.size_bytes - 1, req.size_bytes), auth="oauth"),
                        sandbox_json={"success": True})
        status = ""
        for _ in range(POLLS):
            r = sender.call(HttpRequest("container_status", "GET", f"{GRAPH}/{container}",
                                        params={"fields": "status_code"}), sandbox_json={"status_code": "FINISHED"})
            status = (r.json or {}).get("status_code", "")
            if r.sandbox or status in ("FINISHED", "ERROR", "EXPIRED"):
                break
            req.sleep(POLL_EVERY_S)
        if status in ("ERROR", "EXPIRED"):
            raise PlatformError(REJECTED, f"container_{status.lower()}", "Instagram could not process the video")
        if status != "FINISHED" and not r.sandbox:
            raise PlatformError(None, "still_processing", f"status {status}", retry_after_s=POLL_EVERY_S)
        done = sender.call(HttpRequest("media_publish", "POST", f"{GRAPH}/{ig}/media_publish",
                                       form={"creation_id": container}), sandbox_json={"id": "<media id>"})
        return PostResult((done.json or {}).get("id") or container, req.privacy, None, {"container": container})

    def reconcile_status(self, req, payload, sender):
        """The stored id is the media container. PUBLISHED -> posted (a container can be published once only);
        FINISHED -> it was never published, publish it now (Instagram refuses a second publish of one container);
        IN_PROGRESS -> ask again later; ERROR / EXPIRED -> rejected."""
        ig = req.account.get("external_ref") or "<ig-user-id>"
        r = sender.call(HttpRequest("container_status", "GET", f"{GRAPH}/{req.resume_id}", params={"fields": "status_code"}))
        status = (r.json or {}).get("status_code", "")
        if status == "PUBLISHED":
            return PostResult(req.resume_id, req.privacy, None, {"container": req.resume_id, "reconciled": "PUBLISHED"})
        if status in ("ERROR", "EXPIRED"):
            raise PlatformError(REJECTED, f"container_{status.lower()}", "Instagram could not process the video")
        if status != "FINISHED":
            raise PlatformError(None, "still_processing", f"status {status or 'unknown'}", retry_after_s=POLL_EVERY_S)
        done = sender.call(HttpRequest("media_publish", "POST", f"{GRAPH}/{ig}/media_publish",
                                       form={"creation_id": req.resume_id}))
        return PostResult((done.json or {}).get("id") or req.resume_id, req.privacy, None,
                          {"container": req.resume_id, "reconciled": "published now"})

    def _publish_live(self, video_uri, platform, caption, ai_label):
        raise PlatformError(REJECTED, "use_publish_post", "live posting goes through publish_post with an approval")
