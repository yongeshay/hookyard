"""Routes a post to the adapter for its platform. HOOKYARD_PUBLISH=router uses tiktok, instagram and youtube together."""
from __future__ import annotations

from hookyard_engine.platforms.errors import Refusal
from hookyard_engine.slots import Publish

from . import instagram, tiktok, youtube


class Plugin(Publish):
    name = "router"

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._by_platform = {}
        for mod in (tiktok, instagram, youtube):
            p = mod.Plugin(settings=self.settings, tracker=self.tracker, recorder=self.recorder)
            self._by_platform[p.platform] = p

    def publish_post(self, conn, post_id, **kw):
        platform = conn.execute("select platform from posts where id=%s", (post_id,)).fetchone()
        if platform is None:
            raise Refusal(f"post {post_id} does not exist")
        return self._by_platform[platform["platform"]].publish_post(conn, post_id, **kw)

    def publish(self, video_uri, platform, caption, ai_label=True):
        return self._by_platform[platform].publish(video_uri, platform, caption, ai_label)

    def _publish_live(self, video_uri, platform, caption, ai_label):
        return self._by_platform[platform]._publish_live(video_uri, platform, caption, ai_label)
