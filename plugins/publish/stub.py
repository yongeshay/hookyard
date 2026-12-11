"""publish plug-ins. One module per implementation; each defines a class named Plugin."""
from hookyard_engine.platforms.errors import PlatformError
from hookyard_engine.platforms.guard import require_disclosure
from hookyard_engine.platforms.http import HttpRequest
from hookyard_engine.platforms.publisher import PlatformPublisher, PostRequest, PostResult
from hookyard_engine.platforms.ratelimit import DAY, Rule
from hookyard_engine.slots import Publish


class Plugin(PlatformPublisher):
    """Offline stub for every platform. Same door, preconditions, limiter and recording as the real adapters, one
    placeholder request per post. Sandbox on (default): records and refuses. Sandbox off: pretends (no network)."""
    name = "stub"
    provider = "stub"
    platform = ""            # accepts any of the three platforms
    CREATING_STEPS = frozenset({"stub_publish"})

    def _load(self, conn, post_id):
        self.platform = conn.execute("select platform from posts where id=%s", (post_id,)).fetchone()["platform"]
        return super()._load(conn, post_id)

    def rate_buckets(self, row):
        return [(f"stub:{row['account_id']}:post", [Rule("stub_posts_24h", DAY, 1000)])]

    def build_payload(self, req: PostRequest) -> dict:
        ai = require_disclosure(is_ai_presenter=req.ai_presenter, ai_disclosed=req.ai_label, where="stub")
        return {"_ai_disclosure": {"field": "stub.ai_generated", "value": ai}, "caption": req.caption, "ai_generated": ai}

    def execute(self, req: PostRequest, payload: dict, sender) -> PostResult:
        r = sender.call(HttpRequest("stub_publish", "POST", "https://stub.invalid/publish", auth="none",
                                    json={k: v for k, v in payload.items() if not k.startswith("_")}),
                        sandbox_json={"id": f"stub-post-{req.platform}"})
        return PostResult(f"stub-post-{req.post_id}", req.privacy)

    def reconcile_status(self, req, payload, sender):
        r = sender.call(HttpRequest("stub_status", "GET", f"https://stub.invalid/status/{req.resume_id}", auth="none"))
        return PostResult(req.resume_id, req.privacy) if (r.json or {}).get("published") else None

    def publish(self, video_uri, platform, caption, ai_label=True):
        return Publish.publish(self, video_uri, platform, caption, ai_label)

    def _publish_live(self, video_uri: str, platform: str, caption: str, ai_label: bool) -> dict:
        return {"state": "posted", "external_id": f"stub-post-{platform}"}
