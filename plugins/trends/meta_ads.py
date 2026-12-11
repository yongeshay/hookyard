"""Meta Ad Library API source: public, active ads for a search term (official API).

Activates only when META_AD_LIBRARY_TOKEN is set (a user access token from an app on Meta for Developers, for an
account that has completed identity and location confirmation at facebook.com/ID). Important limit: outside the
EU and UK the API returns only political and social-issue ads, so this source asks for EU countries
(HOOKYARD_META_AD_COUNTRIES, default "DE"). Impressions and spend are not given for these commercial ads, so the
only observed value is the delivery start date. We store the ad's page name, the first line of its text as a research
note, and the public archive link; never the ad's video. The token is sent in a header and stripped from any URL.
"""
import json
import os
import urllib.parse

from hookyard_engine.slots import Trends
from plugins.trends._http import SourceError, get_json

FIELDS = "id,page_name,ad_creative_bodies,ad_delivery_start_time,ad_snapshot_url,publisher_platforms"


def clean_snapshot_url(url: str) -> str:
    """Drop access_token (and any other credential-like query value) from an ad_snapshot_url."""
    p = urllib.parse.urlsplit(url or "")
    q = [(k, v) for k, v in urllib.parse.parse_qsl(p.query) if "token" not in k.lower() and k.lower() != "key"]
    return urllib.parse.urlunsplit((p.scheme, p.netloc, p.path, urllib.parse.urlencode(q), ""))


class Plugin(Trends):
    name = "meta_ads"

    def _token(self) -> str:
        return os.environ.get("META_AD_LIBRARY_TOKEN", "").strip()

    def available(self) -> bool:
        return bool(self._token())

    def status(self) -> dict[str, str]:
        return dict(getattr(self, "_status", {}))

    def _get(self, params: dict) -> dict:  # replaced in tests
        version = os.environ.get("HOOKYARD_META_GRAPH_VERSION", "v26.0")
        return get_json(f"https://graph.facebook.com/{version}/ads_archive", params,
                        {"Authorization": f"Bearer {self._token()}"})

    def fetch(self, profile: dict, limit: int = 40, brief: dict | None = None) -> list[dict]:
        if not self.available():
            self._status = {"meta_ads": "inactive: META_AD_LIBRARY_TOKEN not set"}
            return []
        brief = brief or {}
        term = (brief.get("category") or brief.get("product") or profile.get("name") or "").strip()[:100]
        countries = [c.strip() for c in os.environ.get("HOOKYARD_META_AD_COUNTRIES", "DE").split(",") if c.strip()]
        params = {"search_terms": term, "ad_reached_countries": json.dumps(countries), "ad_active_status": "ACTIVE",
                  "ad_type": "ALL", "fields": FIELDS, "limit": min(limit, 25)}
        try:
            data = self._get(params)
        except SourceError as exc:
            self._status = {"meta_ads": f"error: {exc}"}
            raise
        rows = []
        for ad in data.get("data", []):
            bodies = ad.get("ad_creative_bodies") or [""]
            link = clean_snapshot_url(ad.get("ad_snapshot_url", ""))
            rows.append({
                "kind": "ad", "title": f"Active ad by {ad.get('page_name', 'unknown page')}"[:200], "source": "meta_ads",
                "evidence": link or None, "evidence_url": link or None, "score": None,
                "observed": {"delivery_start": ad.get("ad_delivery_start_time"), "countries": countries},
                "data": {"opening_line": (bodies[0] or "")[:140], "platforms": ad.get("publisher_platforms", []),
                         "note": "research note on a public ad's angle; copy the idea, never the creative"},
            })
        self._status = {"meta_ads": f"ok: {len(rows)} rows" if rows else "ok: 0 rows"}
        return rows[:limit]
