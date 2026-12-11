import json

import pytest

from hookyard_engine.config import load_settings
from hookyard_engine.registry import get_plugin
from plugins.trends import meta_ads, seed, youtube
from plugins.trends._http import SourceError

PROFILE = {"name": "Demo", "slug": "demo"}


def plug(name, **env):
    return get_plugin("trends", name, settings=load_settings(env))


def test_seed_works_with_no_keys_and_is_honest(monkeypatch):
    rows = plug("seed").fetch(PROFILE, 100)
    lib = seed.load_library()
    assert len(rows) == len(lib["entries"]) >= 30
    assert "not live" in lib["label"].lower() and "SEED LIBRARY" in lib["label"]
    for r in rows:
        assert r["source"] == "seed" and r["evidence"] == "seed" and r["evidence_url"] is None
        assert r["observed"] is None and r["score"] is None
        assert r["data"]["label"] == "seed library, not live"
        assert r["kind"] in ("format", "hook")
    assert {r["kind"] for r in rows} == {"format", "hook"}
    assert len({r["title"] for r in rows}) == len(rows)


def test_sources_are_inactive_without_keys(monkeypatch):
    monkeypatch.delenv("YOUTUBE_API_KEY", raising=False)
    monkeypatch.delenv("META_AD_LIBRARY_TOKEN", raising=False)
    for name in ("youtube", "meta_ads"):
        p = plug(name)
        p._get = lambda params: pytest.fail("must not call the network without a key")
        assert not p.available() and p.fetch(PROFILE) == []
        assert "inactive" in list(p.status().values())[0]


YT = {"items": [
    {"id": "aaa", "snippet": {"title": "Short one", "channelTitle": "C1", "publishedAt": "2026-12-01T00:00:00Z"},
     "statistics": {"viewCount": "1500", "likeCount": "90", "commentCount": "4"}, "contentDetails": {"duration": "PT45S"}},
    {"id": "bbb", "snippet": {"title": "Long one"}, "statistics": {"viewCount": "99999999"},
     "contentDetails": {"duration": "PT12M3S"}},
    {"id": "ccc", "snippet": {"title": "Short two"}, "statistics": {"viewCount": "9000"},
     "contentDetails": {"duration": "PT1M"}},
]}


def test_youtube_rows_have_link_and_only_observed_numbers(monkeypatch):
    monkeypatch.setenv("YOUTUBE_API_KEY", "fake-youtube-key")
    p = plug("youtube")
    seen = {}
    p._get = lambda params: seen.update(params) or YT
    rows = p.fetch(PROFILE)
    assert seen["chart"] == "mostPopular" and "key" not in seen            # key travels in a header, not the query
    assert [r["title"] for r in rows] == ["Short two", "Short one"]        # long video filtered, most views first
    r = rows[1]
    assert r["evidence"] == r["evidence_url"] == "https://www.youtube.com/watch?v=aaa" and r["source"] == "youtube"
    assert r["observed"]["views"] == 1500 and r["observed"]["likes"] == 90 and r["observed"]["duration_s"] == 45
    assert "fake-youtube-key" not in json.dumps(rows)


def test_youtube_error_is_reported_without_url_or_key(monkeypatch):
    monkeypatch.setenv("YOUTUBE_API_KEY", "fake-youtube-key")
    p = plug("youtube")
    p._get = lambda params: (_ for _ in ()).throw(SourceError("HTTP403"))
    with pytest.raises(SourceError):
        p.fetch(PROFILE)
    assert p.status() == {"youtube": "error: HTTP403"}


def test_parse_duration():
    assert youtube.parse_duration("PT45S") == 45 and youtube.parse_duration("PT1M") == 60
    assert youtube.parse_duration("PT1H2M3S") == 3723 and youtube.parse_duration("garbage") is None


META = {"data": [{"id": "1", "page_name": "Some Shop", "ad_creative_bodies": ["A very long opening line " * 20],
                  "ad_delivery_start_time": "2026-11-20",
                  "ad_snapshot_url": "https://www.facebook.com/ads/archive/render_ad/?id=1&access_token=SECRETTOKEN",
                  "publisher_platforms": ["instagram"]}]}


def test_meta_rows_never_contain_the_token(monkeypatch):
    monkeypatch.setenv("META_AD_LIBRARY_TOKEN", "SECRETTOKEN")
    p = plug("meta_ads")
    seen = {}
    p._get = lambda params: seen.update(params) or META
    rows = p.fetch(PROFILE, brief={"category": "desk lamps"})
    assert seen["search_terms"] == "desk lamps" and seen["ad_reached_countries"] == '["DE"]'
    assert "access_token" not in seen
    assert rows[0]["kind"] == "ad" and rows[0]["source"] == "meta_ads" and len(rows[0]["data"]["opening_line"]) <= 140
    assert "SECRETTOKEN" not in json.dumps(rows) and rows[0]["evidence_url"].endswith("render_ad/?id=1")
    assert rows[0]["observed"]["delivery_start"] == "2026-11-20"


def test_auto_merges_live_first_then_seed_and_survives_a_broken_source(monkeypatch):
    monkeypatch.setenv("YOUTUBE_API_KEY", "k")
    monkeypatch.setenv("META_AD_LIBRARY_TOKEN", "t")
    p = plug("auto")
    yt, meta, _ = p.sources
    yt._get = lambda params: YT
    meta._get = lambda params: (_ for _ in ()).throw(SourceError("HTTP400"))
    rows = p.fetch(PROFILE, 10)
    assert [r["source"] for r in rows[:2]] == ["youtube", "youtube"] and rows[2]["source"] == "seed" and len(rows) == 10
    st = p.status()
    assert st["youtube"].startswith("ok") and "HTTP400" in st["meta_ads"] and "not live" in st["seed"]


def test_auto_with_no_keys_is_seed_only(monkeypatch):
    monkeypatch.delenv("YOUTUBE_API_KEY", raising=False)
    monkeypatch.delenv("META_AD_LIBRARY_TOKEN", raising=False)
    p = plug("auto")
    rows = p.fetch(PROFILE, 40)
    assert {r["source"] for r in rows} == {"seed"} and "inactive" in p.status()["youtube"]
