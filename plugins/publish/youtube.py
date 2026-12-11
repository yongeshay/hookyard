"""YouTube Shorts through the Data API v3 videos.insert (resumable upload).

Sequence:
  1. POST https://youtube.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status
       headers X-Upload-Content-Length, X-Upload-Content-Type; body: snippet + status JSON -> Location header = session URI
  2. PUT  <session URI>  with the mp4 (200/201 and the video resource). A transient failure re-sends the file to the
       same session URI; resuming from the 308 Range offset is not implemented (documented in docs/PLATFORMS.md)
Scope: https://www.googleapis.com/auth/youtube.upload. AI disclosure: status.containsSyntheticMedia = true.
Shorts have no API flag: a vertical video of 3 minutes or less with #Shorts in the title or description.
An unverified API project's uploads are locked private: the adapter sends private for an account not marked audited and
compares the privacyStatus in the answer (public requested, private returned -> issue needs_audit).
"""
from __future__ import annotations

from hookyard_engine.platforms.errors import PlatformError, REJECTED
from hookyard_engine.platforms.guard import require_disclosure
from hookyard_engine.platforms.http import FileBody, HttpRequest
from hookyard_engine.platforms.publisher import PlatformPublisher, PostRequest, PostResult
from hookyard_engine.platforms.ratelimit import DAY, Rule

UPLOAD = "https://youtube.googleapis.com/upload/youtube/v3/videos"
YT_DAILY_UPLOADS = 100          # videos.insert: own quota bucket, 100 a day and 100 a minute per project (videos.insert page)
TITLE_MAX = 100
PRIVACY = {"private": "private", "friends": "unlisted", "public": "public"}


def shorts_title(caption: str) -> str:
    first = caption.strip().splitlines()[0] if caption.strip() else "Short"
    tag = " #Shorts"
    base = first if "#shorts" in first.lower() else first[: TITLE_MAX - len(tag)].rstrip() + tag
    return base[:TITLE_MAX]


class Plugin(PlatformPublisher):
    name = "youtube"
    provider = "youtube"
    platform = "shorts"
    CREATING_STEPS = frozenset({"upload"})

    def rate_buckets(self, row):
        # the upload quota belongs to the Google Cloud project, so it is one bucket for every channel
        return [("youtube:project:post", [Rule("youtube_uploads_24h", DAY, YT_DAILY_UPLOADS)])]

    def build_payload(self, req: PostRequest) -> dict:
        ai = require_disclosure(is_ai_presenter=req.ai_presenter, ai_disclosed=req.ai_label, where="youtube")
        desc = req.caption if "#shorts" in req.caption.lower() else f"{req.caption}\n\n#Shorts"
        return {"_ai_disclosure": {"field": "status.containsSyntheticMedia", "value": ai},
                "body": {"snippet": {"title": shorts_title(req.caption), "description": desc, "categoryId": "22"},
                         "status": {"privacyStatus": PRIVACY[req.privacy], "selfDeclaredMadeForKids": False,
                                    "containsSyntheticMedia": ai}}}

    def execute(self, req: PostRequest, payload: dict, sender) -> PostResult:
        want = payload["body"]["status"]["privacyStatus"]
        start = sender.call(
            HttpRequest("start_session", "POST", UPLOAD, params={"uploadType": "resumable", "part": "snippet,status"},
                        headers={"Content-Type": "application/json; charset=UTF-8",
                                 "X-Upload-Content-Length": str(req.size_bytes), "X-Upload-Content-Type": "video/mp4"},
                        json=payload["body"]),
            sandbox_headers={"Location": "<session uri from Location header>"})
        session = next((v for k, v in start.headers.items() if k.lower() == "location"), None)
        if not session:
            raise PlatformError(None, "no_session_uri", "YouTube did not return an upload session")
        done = sender.call(
            HttpRequest("upload", "PUT", session, headers={"Content-Type": "video/mp4", "Content-Length": str(req.size_bytes)},
                        file=FileBody(req.video_uri, 0, req.size_bytes - 1, req.size_bytes), auth="bearer"),
            sandbox_json={"id": "<video id>", "status": {"uploadStatus": "uploaded", "privacyStatus": want}})
        body = done.json or {}
        got = (body.get("status") or {}).get("privacyStatus", want)
        back = {v: k for k, v in PRIVACY.items()}
        issue = "needs_audit" if want == "public" and got == "private" else None
        return PostResult(body.get("id"), back.get(got, "private"), issue, {"requested": want, "got": got})

    def reconcile_status(self, req, payload, sender):
        """The video id exists only once the upload finished; confirm it with videos.list (part=status)."""
        r = sender.call(HttpRequest("video_status", "GET", "https://youtube.googleapis.com/youtube/v3/videos",
                                    params={"part": "status", "id": req.resume_id}))
        items = (r.json or {}).get("items") or []
        if not items:
            return None
        got = (items[0].get("status") or {}).get("privacyStatus", "private")
        return PostResult(req.resume_id, {v: k for k, v in PRIVACY.items()}.get(got, "private"), None, {"reconciled": got})

    def _publish_live(self, video_uri, platform, caption, ai_label):
        raise PlatformError(REJECTED, "use_publish_post", "live posting goes through publish_post with an approval")
