"""Argus feeds: the day's Scholar Inbox papers and the big AI / robotics news, cached on disk and fetched at most once
an hour. Read-only. Network errors stay in the cache as a note per source; the board keeps the last good items.

Scholar Inbox: its documented user API, `GET https://api.scholar-inbox.com/v1/digest` with `Authorization: Bearer
<key>` (Settings -> API & MCP Access). The key is read from $SCHOLAR_INBOX_API_KEY or ~/.config/argus/scholar_inbox_key
(one line, the owner puts it there; chmod 600) and is sent to that host only.

News: official lab blogs and robotics outlets, kept only when the title names something big (KEYWORDS), and Hacker
News stories over HN_POINTS points in the last NEWS_DAYS days whose title also names something big. No account, no key;
the requests carry a generic user agent and nothing about the owner.
"""
from __future__ import annotations

import email.utils
import json
import os
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

CACHE = Path(os.environ.get("ARGUS_CACHE") or Path.home() / ".cache" / "argus") / "feeds.json"
KEY_FILE = Path.home() / ".config" / "argus" / "scholar_inbox_key"
SCHOLAR_API = "https://api.scholar-inbox.com/v1/digest"
REFRESH_SECONDS = 3600
RETRY_SECONDS = 600          # after a failed fetch, try again sooner than the hour
NEWS_DAYS = 7
NEWS_SHOWN = 6
PAPERS_SHOWN = 6
HN_POINTS = 300
AGENT = "Mozilla/5.0 (X11; Linux x86_64) argus-feeds/1.0"

# (name, feed url, keep every item: the outlet is already about the topic; else only titles matching KEYWORDS)
FEEDS = [
    ("NVIDIA", "https://blogs.nvidia.com/feed/", False),
    ("DeepMind", "https://deepmind.google/blog/rss.xml", False),
    ("OpenAI", "https://openai.com/news/rss.xml", False),
    ("Hugging Face", "https://huggingface.co/blog/feed.xml", False),
    ("The Robot Report", "https://www.therobotreport.com/feed/", False),
    ("IEEE Spectrum", "https://spectrum.ieee.org/feeds/topic/robotics.rss", False),
]
# A title that names one of these is news worth a line: robot foundation models, world models, humanoids, frontier
# model releases. Matched as whole words, case ignored.
KEYWORDS = [
    "GR00T", "Isaac", "Cosmos", "humanoid", "world model", "world models", "VLA", "vision-language-action",
    "robot foundation model", "foundation model", "embodied", "Gemini Robotics", "RT-2", "Optimus", "Figure 0\\d",
    "Atlas", "Boston Dynamics", "Physical Intelligence", "π0", "pi0", "World Labs", "Fei-Fei Li", "Genie",
    "GPT-\\d", "Gemini \\d", "Claude", "Llama \\d", "DeepSeek", "Qwen", "open-weight", "open-source model",
    "dexterous", "manipulation", "bimanual", "teleoperation", "sim-to-real",
]
AI_WORDS = re.compile(r"\b(AI|LLM|GPT|model|models|robot\w*|humanoid|OpenAI|Anthropic|Claude|Gemini|DeepMind|NVIDIA|"
                      r"neural|agent\w*|transformer|diffusion|DeepSeek|Qwen|Llama|Mistral|world model)\b", re.I)
# On Hacker News a brand name alone is mostly talk about it; a release names a version, a robot or world model, or says
# it launches something.
HN_BIG = re.compile(
    r"\b(GPT-\d|Gemini \d|Claude (Opus|Sonnet|Haiku|Fable)? ?\d|Llama \d|Qwen ?\d|DeepSeek[- ]?[VR]?\d|Grok \d|"
    r"Mistral \w+ \d|GR00T|Cosmos|humanoid|world models?|World Labs|Genie \d|Gemini Robotics|Optimus|Figure 0\d|"
    r"Boston Dynamics|Physical Intelligence|VLA)\b"
    r"|\b(launch\w*|releas\w*|introduc\w*|announc\w*|unveil\w*|open[- ]sourc\w*)\b.*\b(model|robot\w*|AI)\b", re.I)
KEY_RE = re.compile(r"(?<!\w)(" + "|".join(KEYWORDS) + r")(?!\w)", re.I)


def _get(url: str, headers: dict | None = None, timeout: float = 12) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": AGENT, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:      # noqa: S310  fixed https URLs above
        return r.read(4 * 2**20)


def _when(text: str | None) -> float:
    if not text:
        return 0.0
    text = text.strip()
    try:
        return email.utils.parsedate_to_datetime(text).timestamp()
    except (TypeError, ValueError):
        pass
    try:
        d = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()
    except ValueError:
        return 0.0


def parse_feed(raw: bytes, source: str) -> list[dict]:
    """Items of an RSS or Atom feed: title, url, source, at (epoch seconds)."""
    root = ET.fromstring(raw)
    out = []
    for el in root.iter():
        tag = el.tag.rsplit("}", 1)[-1]
        if tag not in ("item", "entry"):
            continue
        kids = {c.tag.rsplit("}", 1)[-1]: c for c in el}
        title = " ".join((kids["title"].text or "").split()) if "title" in kids else ""
        link = kids.get("link")
        url = (link.get("href") or link.text or "").strip() if link is not None else ""
        at = _when(next((kids[k].text for k in ("pubDate", "published", "updated", "date") if k in kids), None))
        if title and url.startswith("http"):
            out.append({"title": title, "url": url, "source": source, "at": at})
    return out


def news_from_feeds(items: list[dict], keep_all: bool, now: float) -> list[dict]:
    return [i for i in items if now - i["at"] < NEWS_DAYS * 86400 and (keep_all or KEY_RE.search(i["title"]))]


def hacker_news(now: float) -> list[dict]:
    q = urllib.parse.urlencode({"tags": "story", "hitsPerPage": 200,
                                "numericFilters": f"points>={HN_POINTS},created_at_i>{int(now - NEWS_DAYS * 86400)}"})
    hits = json.loads(_get(f"https://hn.algolia.com/api/v1/search_by_date?{q}"))["hits"]
    return [{"title": h["title"], "url": h.get("url") or f"https://news.ycombinator.com/item?id={h['objectID']}",
             "source": f"Hacker News {h['points']}", "at": float(h["created_at_i"]), "points": h["points"]}
            for h in hits if h.get("title") and HN_BIG.search(h["title"])]


def pick_news(items: list[dict]) -> list[dict]:
    """Newest first, one line per story (the same title or link from two sources counts once)."""
    seen, out = set(), []
    for i in sorted(items, key=lambda i: -i["at"]):
        key = (re.sub(r"\W+", " ", i["title"].lower()).strip(), i["url"].split("?")[0].rstrip("/"))
        if key[0] in seen or key[1] in seen:
            continue
        seen.update(key)
        out.append(i)
    return out[:NEWS_SHOWN]


def scholar_key() -> str:
    key = os.environ.get("SCHOLAR_INBOX_API_KEY", "")
    if not key and KEY_FILE.is_file():
        key = KEY_FILE.read_text(encoding="utf-8").strip()
    return key


def scholar_papers(key: str) -> list[dict]:
    """The latest digest's top papers, as the owner's Scholar Inbox ranks them."""
    raw = json.loads(_get(f"{SCHOLAR_API}?top_k={PAPERS_SHOWN}", {"Authorization": f"Bearer {key}"}))
    rows = raw.get("papers") or raw.get("digest") or raw.get("data") or raw.get("results") or [] \
        if isinstance(raw, dict) else raw
    out = []
    for p in rows if isinstance(rows, list) else []:
        if not isinstance(p, dict) or not p.get("title"):
            continue
        arxiv = str(p.get("arxiv_id") or "")
        url = f"https://arxiv.org/abs/{arxiv}" if arxiv else str(p.get("url") or "")
        score = p.get("ranking_score")
        venue = " ".join(str(p.get("conference") or p.get("source") or "").split())
        short = re.search(r"\(([^()]{2,16})\)$", venue)              # "Conference on ... (NeurIPS)" -> "NeurIPS"
        out.append({"title": " ".join(str(p["title"]).split()), "url": url,
                    "venue": short.group(1) if short else venue[:24],
                    "date": str(p.get("digest_date") or p.get("publication_date") or ""),
                    "relevance": round(100 * (2 * float(score) - 1)) if isinstance(score, (int, float)) else None})
    return out


def fetch(now: float) -> dict:
    """Everything, once, in parallel: {"news", "papers", "errors", "fetched", "scholar"}."""
    errors: dict[str, str] = {}

    def feed(name, url, keep_all):
        try:
            return news_from_feeds(parse_feed(_get(url), name), keep_all, now)
        except Exception as exc:  # noqa: BLE001  one source down does not stop the rest
            errors[name] = type(exc).__name__
            return []

    def hn():
        try:
            return hacker_news(now)
        except Exception as exc:  # noqa: BLE001
            errors["Hacker News"] = type(exc).__name__
            return []

    key = scholar_key()

    def papers():
        if not key:
            return None
        try:
            return scholar_papers(key)
        except Exception as exc:  # noqa: BLE001  never the message: it could echo the request
            errors["Scholar Inbox"] = type(exc).__name__ + (f" {exc.code}" if hasattr(exc, "code") else "")
            return None

    with ThreadPoolExecutor(8) as pool:
        jobs = [pool.submit(feed, *f) for f in FEEDS] + [pool.submit(hn)]
        paper_job = pool.submit(papers)
        news = [i for j in jobs for i in j.result()]
        got = paper_job.result()
    return {"news": pick_news(news), "papers": got or [], "papers_ok": got is not None, "scholar": bool(key),
            "errors": errors, "fetched": now}


def cached(cache: Path = CACHE) -> dict:
    """What the last fetch left on disk, without fetching."""
    try:
        return json.loads(cache.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def stale(feeds: dict, now: float) -> bool:
    """Time to fetch again: an hour on (ten minutes after a failure), or a Scholar Inbox key the last fetch lacked."""
    age = now - feeds.get("fetched", 0)
    return ("news" not in feeds or age >= (RETRY_SECONDS if feeds.get("errors") else REFRESH_SECONDS)
            or (not feeds.get("scholar") and bool(scholar_key())))


def load(now: float, cache: Path = CACHE, fetcher=fetch) -> dict:
    """The cached feeds, fetched again when they are an hour old (ten minutes after a failure). A source that fails
    keeps its last good items."""
    old = cached(cache)
    if not stale(old, now):
        return old
    new = fetcher(now)
    if not new["news"] and old.get("news"):
        new["news"] = old["news"]
    if not new["papers_ok"] and old.get("papers"):
        new["papers"] = old["papers"]
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache.with_suffix(".tmp")
        tmp.write_text(json.dumps(new, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, cache)
    except OSError:
        pass
    return new


if __name__ == "__main__":
    print(json.dumps(load(time.time()), ensure_ascii=False, indent=2))
