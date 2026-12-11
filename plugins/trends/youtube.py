"""YouTube Data API v3 source: metadata of currently most-popular short videos (official API, public data).

Activates only when YOUTUBE_API_KEY is set. Needs: a Google Cloud project with "YouTube Data API v3" enabled
and an API key. Cost: 1 quota unit per call (default 10,000 units a day), and we make one call.
videos.list?chart=mostPopular works with an API key alone. The API has no "is a Short" flag, so we keep videos of
60 seconds or less and say so in the row. We store titles and counts only; no video is downloaded.
"""
import os
import re
from datetime import datetime, timezone

from hookyard_engine.slots import Trends
from plugins.trends._http import SourceError, get_json

ENDPOINT = "https://youtube.googleapis.com/youtube/v3/videos"
SHORT_MAX_S = 60


def parse_duration(iso: str) -> int | None:
    m = re.fullmatch(r"P(?:\d+D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso or "")
    if not m or not any(m.groups()):
        return None
    h, mi, s = (int(x or 0) for x in m.groups())
    return h * 3600 + mi * 60 + s


class Plugin(Trends):
    name = "youtube"

    def _key(self) -> str:
        return os.environ.get("YOUTUBE_API_KEY", "").strip()

    def available(self) -> bool:
        return bool(self._key())

    def status(self) -> dict[str, str]:
        return dict(getattr(self, "_status", {}))

    def _get(self, params: dict) -> dict:  # replaced in tests
        return get_json(ENDPOINT, params, {"x-goog-api-key": self._key()})

    def fetch(self, profile: dict, limit: int = 40, brief: dict | None = None) -> list[dict]:
        if not self.available():
            self._status = {"youtube": "inactive: YOUTUBE_API_KEY not set"}
            return []
        region = os.environ.get("HOOKYARD_YT_REGION", "US")
        params = {"part": "snippet,statistics,contentDetails", "chart": "mostPopular", "regionCode": region,
                  "maxResults": 50}
        if os.environ.get("HOOKYARD_YT_CATEGORY"):
            params["videoCategoryId"] = os.environ["HOOKYARD_YT_CATEGORY"]
        try:
            data = self._get(params)
        except SourceError as exc:
            self._status = {"youtube": f"error: {exc}"}
            raise
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        rows = []
        for v in data.get("items", []):
            secs = parse_duration(v.get("contentDetails", {}).get("duration", ""))
            if secs is None or secs > SHORT_MAX_S:
                continue
            st, sn = v.get("statistics", {}), v.get("snippet", {})
            num = lambda k: int(st[k]) if str(st.get(k, "")).isdigit() else None  # noqa: E731
            url = f"https://www.youtube.com/watch?v={v['id']}"
            rows.append({
                "kind": "hook", "title": sn.get("title", "")[:200], "source": "youtube", "evidence": url,
                "evidence_url": url, "score": num("viewCount"),
                "observed": {"views": num("viewCount"), "likes": num("likeCount"), "comments": num("commentCount"),
                             "duration_s": secs, "published_at": sn.get("publishedAt"), "region": region,
                             "fetched_at": now},
                "data": {"channel": sn.get("channelTitle"), "note": "title of a most-popular video of 60 s or less "
                                                                    "(YouTube has no Shorts flag in the API); idea only"},
            })
        rows.sort(key=lambda r: r["score"] or 0, reverse=True)
        self._status = {"youtube": f"ok: {len(rows)} rows" if rows else
                        "ok: 0 rows (none of the 50 most popular were 60 s or less)"}
        return rows[:limit]
