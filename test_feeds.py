import json

import feeds

RSS = b"""<?xml version="1.0"?><rss><channel>
<item><title>NVIDIA Releases GR00T N2 for Humanoid Robots</title><link>https://n.example/groot</link>
<pubDate>Tue, 08 Dec 2026 10:00:00 GMT</pubDate></item>
<item><title>Gaming GPUs on sale</title><link>https://n.example/sale</link><pubDate>Tue, 08 Dec 2026 11:00:00 GMT</pubDate></item>
<item><title>Old world model news</title><link>https://n.example/old</link><pubDate>Tue, 01 Sep 2026 10:00:00 GMT</pubDate></item>
</channel></rss>"""
ATOM = b"""<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">
<entry><title>Marble: a world model from World Labs</title><link href="https://w.example/marble"/>
<updated>2026-12-07T09:00:00Z</updated></entry></feed>"""
NOW = feeds._when("2026-12-09T12:00:00Z")


def test_feeds_keep_this_weeks_titles_that_name_something_big():
    items = feeds.parse_feed(RSS, "NVIDIA") + feeds.parse_feed(ATOM, "Blog")
    kept = feeds.news_from_feeds(items, keep_all=False, now=NOW)
    assert [i["title"] for i in kept] == ["NVIDIA Releases GR00T N2 for Humanoid Robots",
                                         "Marble: a world model from World Labs"]
    assert kept[1]["url"] == "https://w.example/marble"


def test_hacker_news_wants_a_release_not_talk_about_a_brand():
    big = feeds.HN_BIG.search
    assert big("Qwen4-35B-A3B") and big("Introducing Claude Opus 6") and big("GR00T N2 is out")
    assert big("Meta releases an open-source robot model")
    assert not big("Claude still falls for old jailbreak exploits")
    assert not big("I gave Claude a $100 drone")


def test_the_same_story_from_two_sources_shows_once_newest_first():
    a = {"title": "GR00T N2", "url": "https://x/a?utm=1", "source": "NVIDIA", "at": 2.0}
    b = {"title": "GR00T  n2", "url": "https://y/b", "source": "HN", "at": 1.0}
    c = {"title": "Other", "url": "https://x/a", "source": "HN", "at": 3.0}
    assert feeds.pick_news([a, c]) == [c]                  # the same link (query dropped): the newer stays
    assert feeds.pick_news([b, a]) == [a]                  # the same title (case, spaces ignored)


def test_scholar_papers_link_arxiv_and_show_the_sites_relevance(monkeypatch):
    seen = {}

    def fake_get(url, headers=None, timeout=12):
        seen["url"], seen["auth"] = url, (headers or {}).get("Authorization")
        return json.dumps({"success": True, "papers": [
            {"title": "ReaDiT  Guidance", "arxiv_id": "2609.04649", "ranking_score": 0.9, "conference": "",
             "digest_date": "2026-09-07"}, {"title": ""},
            {"title": "B", "conference": "Conference on Neural Information Processing Systems (NeurIPS)"}]}).encode()

    monkeypatch.setattr(feeds, "_get", fake_get)
    assert feeds.scholar_papers("k") == [{"title": "ReaDiT Guidance", "url": "https://arxiv.org/abs/2609.04649",
                                          "venue": "", "date": "2026-09-07", "relevance": 80},
                                         {"title": "B", "url": "", "venue": "NeurIPS", "date": "", "relevance": None}]
    assert seen["auth"] == "Bearer k" and seen["url"].startswith("https://api.scholar-inbox.com/v1/digest?")


def test_the_cache_is_used_for_an_hour_and_keeps_good_items_when_a_fetch_fails(tmp_path):
    cache = tmp_path / "feeds.json"
    calls = []

    def ok(now):
        calls.append(now)
        return {"news": [{"title": "n"}], "papers": [{"title": "p"}], "papers_ok": True, "scholar": True,
                "errors": {}, "fetched": now}

    def down(now):
        calls.append(now)
        return {"news": [], "papers": [], "papers_ok": False, "scholar": True,
                "errors": {"Hacker News": "URLError"}, "fetched": now}

    assert feeds.load(1000, cache, ok)["news"] == [{"title": "n"}]
    assert feeds.load(1000 + 1800, cache, down) and len(calls) == 1               # fresh: no fetch
    after = feeds.load(1000 + 3700, cache, down)
    assert after["news"] == [{"title": "n"}] and after["papers"] == [{"title": "p"}]   # last good items kept
    assert feeds.stale(after, 3700 + 1000 + 601)                                  # a failure retries in 10 minutes


def test_a_new_scholar_key_is_used_without_waiting_for_the_hour(monkeypatch):
    fresh = {"news": [], "scholar": False, "errors": {}, "fetched": 1000}
    monkeypatch.setattr(feeds, "scholar_key", lambda: "")
    assert not feeds.stale(fresh, 1100)
    monkeypatch.setattr(feeds, "scholar_key", lambda: "k")
    assert feeds.stale(fresh, 1100)
