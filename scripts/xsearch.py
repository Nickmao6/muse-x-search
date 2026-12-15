#!/usr/bin/env python3
"""
muse-x-search: Zero-cost, compliant X (Twitter) public search & post reader for Meta Muse.

Zero third-party dependencies (Python 3.9+ standard library only).
Architecture:
  - Stage 1 (Discovery): Free-tier web search APIs (Tavily 1,000 credits/mo or Exa $10/mo free,
    no credit card) scoped to x.com / twitter.com, OR zero-key query planning for Meta Muse's
    built-in web search.
  - Stage 2 (Enrichment): Official, unauthenticated X oEmbed endpoint (publish.x.com/oembed)
    to recover full post text, author name/handle, language, links, and publish date.
  - Guardrails: Persistent SQLite cache (avoid redundant API calls and oEmbed 429s), monthly
    free-tier quota ledger, strict URL normalization & post_id deduplication.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import html
import json
import os
import re
import sqlite3
import stat
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

USER_AGENT = "muse-x-search/1.0 (+https://github.com/Nickmao6/muse-x-search)"

TAVILY_ENDPOINT = "https://api.tavily.com/search"
EXA_ENDPOINT = "https://api.exa.ai/search"
X_OEMBED_PRIMARY = "https://publish.x.com/oembed"
X_OEMBED_FALLBACK = "https://publish.twitter.com/oembed"

DEFAULT_SEARCH_CACHE_TTL_SEC = 6 * 3600      # 6 hours
DEFAULT_OEMBED_CACHE_TTL_SEC = 7 * 24 * 3600 # 7 days
DEFAULT_TAVILY_MONTHLY_LIMIT = 950           # Stay safely inside 1,000 free credits/mo
DEFAULT_EXA_MONTHLY_LIMIT = 900

X_HOSTS = {
    "x.com",
    "www.x.com",
    "mobile.x.com",
    "m.x.com",
    "twitter.com",
    "www.twitter.com",
    "mobile.twitter.com",
    "m.twitter.com",
    "fxtwitter.com",
    "vxtwitter.com",
    "fixupx.com",
    "fixvx.com",
}

RESERVED_X_PATHS = {
    "",
    "home",
    "explore",
    "search",
    "hashtag",
    "i",
    "settings",
    "notifications",
    "messages",
    "login",
    "logout",
    "signup",
    "intent",
    "compose",
    "tos",
    "privacy",
    "about",
    "jobs",
    "download",
    "share",
}

URL_IN_TEXT_RE = re.compile(
    r"https?://(?:www\.|mobile\.|m\.)?(?:x\.com|twitter\.com|fxtwitter\.com|vxtwitter\.com|fixupx\.com)/[^\s<>\"')\]】》]+"
)
POST_PATH_RE = re.compile(r"^/([A-Za-z0-9_]{1,20})/status(?:es)?/(\d+)(?:/.*)?$", re.IGNORECASE)
I_WEB_STATUS_RE = re.compile(r"^/i/(?:web/)?status/(\d+)(?:/.*)?$", re.IGNORECASE)
PROFILE_PATH_RE = re.compile(r"^/([A-Za-z0-9_]{1,20})/?$")


# ---------------------------------------------------------------------------
# Time, paths, and config helpers
# ---------------------------------------------------------------------------


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def utc_now_iso() -> str:
    return utc_now().replace(microsecond=0).isoformat().replace("+00:00", "Z")


def current_month_key() -> str:
    return utc_now().strftime("%Y-%m")


def default_cache_dir() -> Path:
    env = os.environ.get("MUSE_X_SEARCH_CACHE_DIR")
    if env:
        return Path(env).expanduser()
    return Path.home() / "x-search-cache"


def default_config_file() -> Path:
    env = os.environ.get("MUSE_X_SEARCH_CONFIG")
    if env:
        return Path(env).expanduser()
    return Path.home() / ".config" / "muse-x-search" / "config.json"


def load_config(config_file: Path) -> Dict[str, Any]:
    if not config_file.exists():
        return {}
    try:
        data = json.loads(config_file.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_config(config_file: Path, data: Dict[str, Any]) -> None:
    config_file.parent.mkdir(parents=True, exist_ok=True)
    config_file.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if os.name == "posix":
        try:
            os.chmod(config_file, stat.S_IRUSR | stat.S_IWUSR)  # 0600
        except OSError:
            pass


def mask_key(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    if len(value) <= 10:
        return "*" * len(value)
    return f"{value[:6]}...{value[-4:]}"


def resolve_api_key(env_name: str, config_key: str, config: Dict[str, Any]) -> Optional[str]:
    val = os.environ.get(env_name) or config.get(config_key)
    if isinstance(val, str) and val.strip():
        return val.strip()
    return None


# ---------------------------------------------------------------------------
# X URL parsing, normalization, and extraction
# ---------------------------------------------------------------------------


def parse_x_url(raw_url: str) -> Dict[str, Any]:
    """Normalize an X/Twitter URL and classify it as post, profile, or other."""
    cleaned = raw_url.strip().rstrip(".,;:!?)\"'")
    try:
        parsed = urllib.parse.urlparse(cleaned)
    except Exception:
        return {"kind": "other", "raw_url": cleaned, "canonical_url": cleaned}

    host = (parsed.netloc or "").lower().split(":")[0]
    if host not in X_HOSTS:
        return {"kind": "other", "raw_url": cleaned, "canonical_url": cleaned}

    path = parsed.path or "/"
    m_post = POST_PATH_RE.match(path)
    if m_post:
        handle = m_post.group(1)
        post_id = m_post.group(2)
        canonical = f"https://x.com/{handle}/status/{post_id}"
        return {
            "kind": "post",
            "handle": handle,
            "post_id": post_id,
            "canonical_url": canonical,
            "raw_url": cleaned,
        }

    m_i = I_WEB_STATUS_RE.match(path)
    if m_i:
        post_id = m_i.group(1)
        canonical = f"https://x.com/i/status/{post_id}"
        return {
            "kind": "post",
            "handle": None,
            "post_id": post_id,
            "canonical_url": canonical,
            "raw_url": cleaned,
        }

    m_prof = PROFILE_PATH_RE.match(path)
    if m_prof:
        handle = m_prof.group(1)
        if handle.lower() not in RESERVED_X_PATHS:
            canonical = f"https://x.com/{handle}"
            return {
                "kind": "profile",
                "handle": handle,
                "post_id": None,
                "canonical_url": canonical,
                "raw_url": cleaned,
            }

    return {"kind": "other", "handle": None, "post_id": None, "canonical_url": cleaned, "raw_url": cleaned}


def extract_x_post_urls(text: str) -> List[Dict[str, Any]]:
    """Extract and deduplicate X post URLs from arbitrary free-form text."""
    seen_ids: set[str] = set()
    results: List[Dict[str, Any]] = []
    for match in URL_IN_TEXT_RE.finditer(text or ""):
        info = parse_x_url(match.group(0))
        if info["kind"] != "post":
            continue
        pid = info["post_id"]
        if pid in seen_ids:
            continue
        seen_ids.add(pid)
        results.append(info)
    return results


# ---------------------------------------------------------------------------
# X Official oEmbed HTML Parser
# ---------------------------------------------------------------------------


class _OEmbedHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.in_p = False
        self.after_p = False
        self.in_a = False
        self.lang: Optional[str] = None
        self._p_parts: List[str] = []
        self._links: List[Dict[str, str]] = []
        self._current_href: Optional[str] = None
        self._current_a_text: List[str] = []
        self._date_text: Optional[str] = None

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        attr_map = dict(attrs)
        t = tag.lower()
        if t == "p" and not self.after_p:
            self.in_p = True
            if attr_map.get("lang"):
                self.lang = attr_map["lang"]
        elif t == "br" and self.in_p:
            self._p_parts.append("\n")
        elif t == "a":
            self.in_a = True
            self._current_href = attr_map.get("href")
            self._current_a_text = []

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "p" and self.in_p:
            self.in_p = False
            self.after_p = True
        elif t == "a" and self.in_a:
            text_val = "".join(self._current_a_text).strip()
            if self.in_p and self._current_href:
                self._links.append({"text": text_val, "href": self._current_href})
            elif self.after_p and text_val:
                self._date_text = text_val
            self.in_a = False
            self._current_href = None
            self._current_a_text = []

    def handle_data(self, data: str) -> None:
        if self.in_p:
            self._p_parts.append(data)
        if self.in_a:
            self._current_a_text.append(data)

    @property
    def text(self) -> str:
        raw = "".join(self._p_parts)
        lines = [ln.rstrip() for ln in raw.splitlines()]
        return "\n".join(lines).strip()

    @property
    def links(self) -> List[Dict[str, str]]:
        return self._links

    @property
    def date_raw(self) -> Optional[str]:
        return self._date_text


def parse_oembed_date(raw: Optional[str]) -> Optional[str]:
    if not raw:
        return None
    s = raw.strip()
    for fmt in ("%B %d, %Y", "%b %d, %Y", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(s, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def parse_oembed_payload(payload: Dict[str, Any], fallback_url: str = "") -> Dict[str, Any]:
    html_str = str(payload.get("html") or "")
    parser = _OEmbedHTMLParser()
    parser.feed(html_str)
    parser.close()

    canonical = str(payload.get("url") or fallback_url)
    url_info = parse_x_url(canonical)
    author_url = str(payload.get("author_url") or "")
    author_info = parse_x_url(author_url) if author_url else {}
    handle = url_info.get("handle") or author_info.get("handle")

    return {
        "post_id": url_info.get("post_id"),
        "canonical_url": url_info.get("canonical_url") or canonical,
        "author_name": html.unescape(str(payload.get("author_name") or "")).strip() or None,
        "author_handle": f"@{handle}" if handle else None,
        "author_url": author_info.get("canonical_url") or author_url or None,
        "text": parser.text,
        "lang": parser.lang,
        "published_date": parse_oembed_date(parser.date_raw),
        "published_date_raw": parser.date_raw,
        "links": parser.links,
        "enriched": True,
        "source": "x-oembed",
    }


# ---------------------------------------------------------------------------
# Persistent SQLite Cache & Monthly Free-Tier Quota Ledger
# ---------------------------------------------------------------------------


class CacheStore:
    def __init__(self, cache_dir: Path) -> None:
        self.cache_dir = cache_dir.expanduser().resolve()
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.cache_dir / "cache.sqlite"
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        conn = self._connect()
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS search_cache (
                    cache_key TEXT PRIMARY KEY,
                    provider TEXT NOT NULL,
                    query TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_ts REAL NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS oembed_cache (
                    post_id TEXT PRIMARY KEY,
                    payload_json TEXT NOT NULL,
                    created_ts REAL NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS quota_usage (
                    month TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    credits INTEGER NOT NULL DEFAULT 0,
                    requests INTEGER NOT NULL DEFAULT 0,
                    cache_hits INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (month, provider)
                )
                """
            )
            conn.commit()
        finally:
            conn.close()

    def get_search(self, cache_key: str, ttl_sec: int) -> Optional[Dict[str, Any]]:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT payload_json, created_ts, provider FROM search_cache WHERE cache_key = ?", (cache_key,)
            ).fetchone()
            if not row:
                return None
            if time.time() - float(row["created_ts"]) > ttl_sec:
                return None
            self.record_cache_hit(row["provider"], conn=conn)
            conn.commit()
            return json.loads(row["payload_json"])
        finally:
            conn.close()

    def set_search(self, cache_key: str, provider: str, query: str, payload: Dict[str, Any]) -> None:
        conn = self._connect()
        try:
            conn.execute(
                """
                INSERT OR REPLACE INTO search_cache (cache_key, provider, query, payload_json, created_ts)
                VALUES (?, ?, ?, ?, ?)
                """,
                (cache_key, provider, query, json.dumps(payload, ensure_ascii=False), time.time()),
            )
            conn.commit()
        finally:
            conn.close()

    def get_oembed(self, post_id: str, ttl_sec: int) -> Optional[Dict[str, Any]]:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT payload_json, created_ts FROM oembed_cache WHERE post_id = ?", (post_id,)
            ).fetchone()
            if not row:
                return None
            if time.time() - float(row["created_ts"]) > ttl_sec:
                return None
            self.record_cache_hit("oembed", conn=conn)
            conn.commit()
            return json.loads(row["payload_json"])
        finally:
            conn.close()

    def set_oembed(self, post_id: str, payload: Dict[str, Any]) -> None:
        conn = self._connect()
        try:
            conn.execute(
                "INSERT OR REPLACE INTO oembed_cache (post_id, payload_json, created_ts) VALUES (?, ?, ?)",
                (post_id, json.dumps(payload, ensure_ascii=False), time.time()),
            )
            conn.commit()
        finally:
            conn.close()

    def get_monthly_credits(self, provider: str, month: Optional[str] = None) -> int:
        m = month or current_month_key()
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT credits FROM quota_usage WHERE month = ? AND provider = ?", (m, provider)
            ).fetchone()
            return int(row["credits"]) if row else 0
        finally:
            conn.close()

    def record_usage(self, provider: str, credits: int = 1) -> None:
        m = current_month_key()
        conn = self._connect()
        try:
            conn.execute(
                """
                INSERT INTO quota_usage (month, provider, credits, requests, cache_hits)
                VALUES (?, ?, ?, 1, 0)
                ON CONFLICT(month, provider) DO UPDATE SET
                    credits = credits + excluded.credits,
                    requests = requests + 1
                """,
                (m, provider, int(credits)),
            )
            conn.commit()
        finally:
            conn.close()

    def record_cache_hit(self, provider: str, conn: Optional[sqlite3.Connection] = None) -> None:
        m = current_month_key()
        own = conn is None
        if own:
            conn = self._connect()
        try:
            conn.execute(
                """
                INSERT INTO quota_usage (month, provider, credits, requests, cache_hits)
                VALUES (?, ?, 0, 0, 1)
                ON CONFLICT(month, provider) DO UPDATE SET
                    cache_hits = cache_hits + 1
                """,
                (m, provider),
            )
            if own:
                conn.commit()
        finally:
            if own:
                conn.close()

    def quota_summary(self) -> Dict[str, Any]:
        m = current_month_key()
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT provider, credits, requests, cache_hits FROM quota_usage WHERE month = ? ORDER BY provider",
                (m,),
            ).fetchall()
            search_cached = conn.execute("SELECT COUNT(*) FROM search_cache").fetchone()[0]
            oembed_cached = conn.execute("SELECT COUNT(*) FROM oembed_cache").fetchone()[0]
        finally:
            conn.close()
        return {
            "month": m,
            "cache_dir": str(self.cache_dir),
            "cached_searches": search_cached,
            "cached_oembeds": oembed_cached,
            "usage": [dict(r) for r in rows],
            "free_tier_limits": {
                "tavily_soft_limit": DEFAULT_TAVILY_MONTHLY_LIMIT,
                "tavily_official_free": 1000,
                "exa_soft_limit": DEFAULT_EXA_MONTHLY_LIMIT,
                "oembed": "free (cached 7 days to respect rate limits)",
            },
        }

    def clear(self, *, expired_only: bool = False) -> Dict[str, int]:
        conn = self._connect()
        try:
            if expired_only:
                now_ts = time.time()
                s_del = conn.execute(
                    "DELETE FROM search_cache WHERE (? - created_ts) > ?",
                    (now_ts, DEFAULT_SEARCH_CACHE_TTL_SEC),
                ).rowcount
                o_del = conn.execute(
                    "DELETE FROM oembed_cache WHERE (? - created_ts) > ?",
                    (now_ts, DEFAULT_OEMBED_CACHE_TTL_SEC),
                ).rowcount
            else:
                s_del = conn.execute("DELETE FROM search_cache").rowcount
                o_del = conn.execute("DELETE FROM oembed_cache").rowcount
            conn.commit()
        finally:
            conn.close()
        return {"cleared_searches": s_del, "cleared_oembeds": o_del}


# ---------------------------------------------------------------------------
# HTTP Client & Search/Enrichment Engine
# ---------------------------------------------------------------------------


def default_http_json(
    url: str,
    *,
    method: str = "GET",
    headers: Optional[Dict[str, str]] = None,
    body: Optional[Dict[str, Any]] = None,
    timeout: int = 15,
) -> Dict[str, Any]:
    req_headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    data_bytes = None
    if body is not None:
        data_bytes = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data_bytes, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw)
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")[:300]
        except Exception:
            pass
        raise RuntimeError(f"HTTP {exc.code} from {url}: {err_body or exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Network error contacting {url}: {exc.reason}") from exc


def build_query_plan(
    query: str,
    *,
    author: Optional[str] = None,
    since: Optional[str] = None,
    until: Optional[str] = None,
    lang: Optional[str] = None,
    exclude: Sequence[str] = (),
) -> Dict[str, Any]:
    """Generate clean, high-precision web search queries targeting public X posts."""
    q = query.strip()
    handle = author.lstrip("@").strip() if author else None
    ex_terms = " ".join(f"-{t.strip()}" for t in exclude if t and t.strip())

    date_clauses = []
    if since:
        date_clauses.append(f"after:{since}")
    if until:
        date_clauses.append(f"before:{until}")
    date_str = " ".join(date_clauses)

    lang_hint = ""
    if lang:
        lang_map = {"zh": "中文", "ja": "日本語"}
        lang_hint = lang_map.get(lang.lower(), "")

    queries: List[Dict[str, str]] = []
    if handle:
        q_main = " ".join(p for p in [f"site:x.com/{handle}/status", q, ex_terms, date_str] if p)
        q_legacy = " ".join(p for p in [f"site:twitter.com/{handle}/status", q, ex_terms, date_str] if p)
        queries.append({"purpose": "author_posts_x", "query": q_main})
        queries.append({"purpose": "author_posts_legacy", "query": q_legacy})
    else:
        q_status = " ".join(p for p in ["site:x.com/*/status", q, ex_terms, date_str] if p)
        q_exact = " ".join(p for p in ["site:x.com", f'"{q}"', "status", ex_terms, date_str] if p)
        queries.append({"purpose": "direct_posts", "query": q_status})
        queries.append({"purpose": "exact_phrase_posts", "query": q_exact})
        if lang_hint:
            q_lang = " ".join(p for p in ["site:x.com/*/status", q, lang_hint, ex_terms, date_str] if p)
            queries.append({"purpose": "language_boosted", "query": q_lang})

    return {
        "original_query": q,
        "author": f"@{handle}" if handle else None,
        "since": since,
        "until": until,
        "queries": queries,
        "next_step": (
            "Run one or more of these queries with Meta Muse's built-in web search, then pipe the "
            "resulting text or URLs into: python3 <skill>/scripts/xsearch.py read --from-stdin --json"
        ),
    }


class XSearchEngine:
    def __init__(
        self,
        *,
        cache_dir: Optional[Path] = None,
        config_file: Optional[Path] = None,
        http_fn: Callable[..., Dict[str, Any]] = default_http_json,
    ) -> None:
        self.cache = CacheStore(cache_dir or default_cache_dir())
        self.config_file = (config_file or default_config_file()).expanduser().resolve()
        self.config = load_config(self.config_file)
        self.http_fn = http_fn

    def tavily_key(self) -> Optional[str]:
        return resolve_api_key("TAVILY_API_KEY", "tavily_api_key", self.config)

    def exa_key(self) -> Optional[str]:
        return resolve_api_key("EXA_API_KEY", "exa_api_key", self.config)

    def read_post(self, raw_url: str, *, use_cache: bool = True) -> Dict[str, Any]:
        info = parse_x_url(raw_url)
        if info["kind"] != "post" or not info.get("post_id"):
            raise ValueError(f"Not a valid X/Twitter post status URL: {raw_url}")

        post_id = info["post_id"]
        canonical = info["canonical_url"]

        if use_cache:
            cached = self.cache.get_oembed(post_id, DEFAULT_OEMBED_CACHE_TTL_SEC)
            if cached is not None:
                cached["cached"] = True
                return cached

        params = urllib.parse.urlencode({"url": canonical, "omit_script": "true", "dnt": "true"})
        last_err: Optional[Exception] = None
        payload: Optional[Dict[str, Any]] = None
        for endpoint in (X_OEMBED_PRIMARY, X_OEMBED_FALLBACK):
            try:
                payload = self.http_fn(f"{endpoint}?{params}", method="GET")
                break
            except Exception as exc:
                last_err = exc
        if payload is None:
            raise RuntimeError(f"Failed to read post via official X oEmbed: {last_err}")

        parsed = parse_oembed_payload(payload, fallback_url=canonical)
        parsed["cached"] = False
        parsed["fetched_at"] = utc_now_iso()
        self.cache.set_oembed(post_id, parsed)
        self.cache.record_usage("oembed", credits=0)
        return parsed

    def read_many(self, urls: Sequence[str], *, use_cache: bool = True, delay_sec: float = 0.15) -> Dict[str, Any]:
        seen: set[str] = set()
        posts: List[Dict[str, Any]] = []
        errors: List[Dict[str, str]] = []

        for idx, raw in enumerate(urls):
            info = parse_x_url(raw)
            if info["kind"] != "post":
                errors.append({"url": raw, "error": "Not a valid X status URL"})
                continue
            pid = info["post_id"]
            if pid in seen:
                continue
            seen.add(pid)
            try:
                post = self.read_post(info["canonical_url"], use_cache=use_cache)
                posts.append(post)
                if not post.get("cached") and delay_sec > 0 and idx + 1 < len(urls):
                    time.sleep(delay_sec)
            except Exception as exc:
                errors.append({"url": info["canonical_url"], "error": str(exc)})

        return {"count": len(posts), "posts": posts, "errors": errors}

    def _search_tavily(
        self,
        query: str,
        *,
        author: Optional[str],
        time_range: Optional[str],
        since: Optional[str],
        until: Optional[str],
        max_results: int,
        depth: str,
        monthly_limit: int,
    ) -> Dict[str, Any]:
        key = self.tavily_key()
        if not key:
            raise PermissionError("TAVILY_API_KEY is not configured.")
        cost = 2 if depth == "advanced" else 1
        used = self.cache.get_monthly_credits("tavily")
        if used + cost > monthly_limit:
            raise RuntimeError(
                f"Monthly free-tier safety cap reached for Tavily ({used}/{monthly_limit} credits). "
                "Wait until next month, rely on cached results, or raise --monthly-limit."
            )

        effective_query = f"from:{author.lstrip('@')} {query}" if author else query
        if author:
            include_domains = [f"x.com/{author.lstrip('@')}", f"twitter.com/{author.lstrip('@')}"]
        else:
            include_domains = ["x.com", "twitter.com"]

        body: Dict[str, Any] = {
            "query": effective_query,
            "search_depth": depth,
            "topic": "general",
            "include_domains": include_domains,
            "max_results": max(1, min(20, int(max_results))),
        }
        if time_range:
            body["time_range"] = time_range
        if since:
            body["start_date"] = since
        if until:
            body["end_date"] = until

        resp = self.http_fn(
            TAVILY_ENDPOINT,
            method="POST",
            headers={"Authorization": f"Bearer {key}"},
            body=body,
        )
        self.cache.record_usage("tavily", credits=cost)

        raw_items = resp.get("results") or []
        normalized: List[Dict[str, Any]] = []
        for item in raw_items:
            normalized.append(
                {
                    "url": item.get("url") or "",
                    "title": item.get("title") or "",
                    "snippet": item.get("content") or "",
                    "score": item.get("score"),
                    "published_date": item.get("published_date"),
                }
            )
        return {"provider": "tavily", "credits_used": cost, "raw_results": normalized}

    def _search_exa(
        self,
        query: str,
        *,
        author: Optional[str],
        since: Optional[str],
        until: Optional[str],
        max_results: int,
        monthly_limit: int,
    ) -> Dict[str, Any]:
        key = self.exa_key()
        if not key:
            raise PermissionError("EXA_API_KEY is not configured.")
        used = self.cache.get_monthly_credits("exa")
        if used + 1 > monthly_limit:
            raise RuntimeError(
                f"Monthly free-tier safety cap reached for Exa ({used}/{monthly_limit} requests)."
            )

        effective_query = f"@{author.lstrip('@')} {query}" if author else query
        body: Dict[str, Any] = {
            "query": effective_query,
            "includeDomains": ["x.com", "twitter.com"],
            "numResults": max(1, min(20, int(max_results))),
            "contents": {"text": {"maxCharacters": 800}},
        }
        if since:
            body["startPublishedDate"] = since
        if until:
            body["endPublishedDate"] = until

        resp = self.http_fn(
            EXA_ENDPOINT,
            method="POST",
            headers={"x-api-key": key},
            body=body,
        )
        self.cache.record_usage("exa", credits=1)

        raw_items = resp.get("results") or []
        normalized: List[Dict[str, Any]] = []
        for item in raw_items:
            normalized.append(
                {
                    "url": item.get("url") or "",
                    "title": item.get("title") or "",
                    "snippet": item.get("text") or item.get("snippet") or "",
                    "score": item.get("score"),
                    "published_date": (item.get("publishedDate") or "")[:10] or None,
                }
            )
        return {"provider": "exa", "credits_used": 1, "raw_results": normalized}

    def search(
        self,
        query: str,
        *,
        provider: str = "auto",
        author: Optional[str] = None,
        time_range: Optional[str] = None,
        since: Optional[str] = None,
        until: Optional[str] = None,
        lang: Optional[str] = None,
        max_results: int = 8,
        depth: str = "basic",
        posts_only: bool = True,
        enrich: bool = True,
        use_cache: bool = True,
        monthly_limit: Optional[int] = None,
    ) -> Dict[str, Any]:
        query = query.strip()
        if not query:
            raise ValueError("Search query cannot be empty.")

        chosen = provider.lower().strip()
        if chosen == "auto":
            if self.tavily_key():
                chosen = "tavily"
            elif self.exa_key():
                chosen = "exa"
            else:
                # Zero-key graceful fallback: return query plan for Meta Muse's built-in web search
                return {
                    "mode": "zero_key_fallback",
                    "provider": "none",
                    "message": (
                        "No free search API key configured yet (TAVILY_API_KEY or EXA_API_KEY). "
                        "Use the generated query_plan below with Meta Muse's built-in web search, "
                        "then pass any found x.com status URLs into 'xsearch.py read --from-stdin --json' "
                        "to fetch full post text via free official X oEmbed."
                    ),
                    "query_plan": build_query_plan(
                        query, author=author, since=since, until=until, lang=lang
                    ),
                }

        cache_sig = json.dumps(
            {
                "provider": chosen,
                "query": query,
                "author": author,
                "time_range": time_range,
                "since": since,
                "until": until,
                "lang": lang,
                "max_results": max_results,
                "depth": depth,
                "posts_only": posts_only,
                "enrich": enrich,
            },
            sort_keys=True,
            ensure_ascii=False,
        )
        cache_key = hashlib.sha256(cache_sig.encode("utf-8")).hexdigest()

        if use_cache:
            cached = self.cache.get_search(cache_key, DEFAULT_SEARCH_CACHE_TTL_SEC)
            if cached is not None:
                cached["cached"] = True
                return cached

        # Request slightly more raw candidates so post-filtering & deduplication yield rich results
        fetch_n = min(20, max(max_results * 2, 10))
        if chosen == "tavily":
            raw_bundle = self._search_tavily(
                query,
                author=author,
                time_range=time_range,
                since=since,
                until=until,
                max_results=fetch_n,
                depth=depth,
                monthly_limit=monthly_limit or DEFAULT_TAVILY_MONTHLY_LIMIT,
            )
        elif chosen == "exa":
            raw_bundle = self._search_exa(
                query,
                author=author,
                since=since,
                until=until,
                max_results=fetch_n,
                monthly_limit=monthly_limit or DEFAULT_EXA_MONTHLY_LIMIT,
            )
        else:
            raise ValueError(f"Unsupported provider '{chosen}'. Use auto, tavily, or exa.")

        seen_keys: set[str] = set()
        results: List[Dict[str, Any]] = []
        author_filter = author.lstrip("@").lower() if author else None

        for raw in raw_bundle["raw_results"]:
            info = parse_x_url(raw.get("url") or "")
            kind = info["kind"]
            if posts_only and kind != "post":
                continue
            if not posts_only and kind == "other":
                continue

            if author_filter and info.get("handle") and info["handle"].lower() != author_filter:
                continue

            dedup_key = f"post:{info['post_id']}" if kind == "post" else f"url:{info['canonical_url'].lower()}"
            if dedup_key in seen_keys:
                continue
            seen_keys.add(dedup_key)

            item: Dict[str, Any] = {
                "kind": kind,
                "post_id": info.get("post_id"),
                "canonical_url": info["canonical_url"],
                "author_handle": f"@{info['handle']}" if info.get("handle") else None,
                "author_name": None,
                "text": (raw.get("snippet") or "").strip(),
                "title": (raw.get("title") or "").strip(),
                "published_date": raw.get("published_date"),
                "lang": None,
                "links": [],
                "search_score": raw.get("score"),
                "enriched": False,
            }

            if enrich and kind == "post":
                try:
                    enriched = self.read_post(info["canonical_url"], use_cache=use_cache)
                    item["author_name"] = enriched.get("author_name")
                    item["author_handle"] = enriched.get("author_handle") or item["author_handle"]
                    if enriched.get("text"):
                        item["text"] = enriched["text"]
                    item["published_date"] = enriched.get("published_date") or item["published_date"]
                    item["lang"] = enriched.get("lang")
                    item["links"] = enriched.get("links") or []
                    item["enriched"] = True
                except Exception as exc:
                    item["enrich_note"] = f"Fallback to search snippet ({exc})"

            if lang and item.get("lang") and item["lang"].lower() != lang.lower():
                continue

            results.append(item)
            if len(results) >= max_results:
                break

        payload = {
            "mode": "free_api",
            "provider": chosen,
            "query": query,
            "author": f"@{author.lstrip('@')}" if author else None,
            "count": len(results),
            "cached": False,
            "fetched_at": utc_now_iso(),
            "results": results,
            "caveat": (
                "Free web-index search covers publicly indexed X posts; very recent (<10 min) "
                "or unindexed low-visibility posts may not appear."
            ),
        }
        self.cache.set_search(cache_key, chosen, query, payload)
        return payload

    def doctor(self, *, live_check: bool = True) -> Dict[str, Any]:
        checks: List[Dict[str, Any]] = []
        checks.append(
            {
                "name": "cache_sqlite",
                "status": "pass",
                "detail": f"SQLite cache ready at {self.cache.db_path}",
            }
        )
        t_key = self.tavily_key()
        e_key = self.exa_key()
        checks.append(
            {
                "name": "tavily_free_api",
                "status": "pass" if t_key else "info",
                "detail": f"Configured ({mask_key(t_key)})"
                if t_key
                else "Not configured (optional; free 1,000 credits/mo at https://app.tavily.com)",
            }
        )
        checks.append(
            {
                "name": "exa_free_api",
                "status": "pass" if e_key else "info",
                "detail": f"Configured ({mask_key(e_key)})"
                if e_key
                else "Not configured (optional; free $10/mo at https://dashboard.exa.ai)",
            }
        )

        oembed_ok = True
        if live_check:
            try:
                sample = self.read_post("https://x.com/jack/status/20", use_cache=False)
                checks.append(
                    {
                        "name": "x_official_oembed",
                        "status": "pass",
                        "detail": f"Live check OK (read @jack post from {sample.get('published_date')})",
                    }
                )
            except Exception as exc:
                oembed_ok = False
                checks.append(
                    {
                        "name": "x_official_oembed",
                        "status": "fail",
                        "detail": f"Live check failed: {exc}",
                    }
                )
        else:
            checks.append({"name": "x_official_oembed", "status": "info", "detail": "Skipped (--offline)"})

        return {
            "healthy": oembed_ok,
            "config_file": str(self.config_file),
            "cache_dir": str(self.cache.cache_dir),
            "checks": checks,
        }


# ---------------------------------------------------------------------------
# Formatting & CLI
# ---------------------------------------------------------------------------


def format_markdown(data: Dict[str, Any]) -> str:
    if data.get("mode") == "zero_key_fallback":
        plan = data["query_plan"]
        lines = [
            f"### Zero-Key X Search Plan: `{plan['original_query']}`",
            "",
            f"> {data['message']}",
            "",
        ]
        for q in plan["queries"]:
            lines.append(f"- **{q['purpose']}**: `{q['query']}`")
        return "\n".join(lines)

    items = data.get("results") or data.get("posts")
    if items is None and "canonical_url" in data:
        items = [data]

    if not items:
        return "_No matching public X posts found._"

    lines: List[str] = []
    if "query" in data:
        cached_tag = " (cached)" if data.get("cached") else ""
        lines.append(f"### X Search Results: `{data['query']}` via `{data.get('provider')}`{cached_tag}")
        lines.append("")

    for idx, it in enumerate(items, 1):
        who = it.get("author_name") or it.get("author_handle") or "Unknown"
        handle = it.get("author_handle") or ""
        author_label = f"{who} ({handle})" if handle and handle not in who else who
        date_str = f" · {it['published_date']}" if it.get("published_date") else ""
        badge = " [full oEmbed]" if it.get("enriched") else " [snippet]"
        lines.append(f"{idx}. **{author_label}**{date_str}{badge}")
        body = (it.get("text") or "").strip()
        for bl in body.splitlines():
            lines.append(f"   > {bl}")
        lines.append(f"   - Link: {it.get('canonical_url')}")
        lines.append("")

    return "\n".join(lines).rstrip()


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", dest="json", action="store_true", default=argparse.SUPPRESS, help="Output structured JSON")

    parser = argparse.ArgumentParser(
        prog="xsearch.py",
        description="muse-x-search: Zero-cost, compliant X public search & official oEmbed post reader.",
    )
    parser.add_argument("--cache-dir", type=Path, default=None, help="Override cache directory (default: ~/x-search-cache)")
    parser.add_argument(
        "--config-file",
        type=Path,
        default=None,
        help="Override config JSON path (default: ~/.config/muse-x-search/config.json)",
    )
    parser.add_argument("--json", dest="json", action="store_true", default=False, help="Output structured JSON")

    sub = parser.add_subparsers(dest="command", required=True)

    p_search = sub.add_parser("search", parents=[common], help="Search publicly indexed X posts via free APIs + official oEmbed")
    p_search.add_argument("query", help="Keywords or natural-language topic")
    p_search.add_argument("--provider", choices=("auto", "tavily", "exa"), default="auto")
    p_search.add_argument("--author", default=None, help="Filter by X username (with or without @)")
    p_search.add_argument("--time-range", choices=("day", "week", "month", "year"), default=None)
    p_search.add_argument("--since", default=None, help="Start date YYYY-MM-DD")
    p_search.add_argument("--until", default=None, help="End date YYYY-MM-DD")
    p_search.add_argument("--lang", default=None, help="Language code filter (e.g. zh, en, ja)")
    p_search.add_argument("--max", type=int, default=8, help="Max posts to return (1-20)")
    p_search.add_argument("--depth", choices=("basic", "advanced"), default="basic", help="Tavily depth (basic=1 credit)")
    p_search.add_argument("--include-profiles", action="store_true", help="Include X profile pages, not only posts")
    p_search.add_argument("--no-enrich", action="store_true", help="Skip official X oEmbed full-text enrichment")
    p_search.add_argument("--no-cache", action="store_true", help="Bypass local SQLite cache")
    p_search.add_argument("--monthly-limit", type=int, default=None, help="Override monthly free-tier safety limit")

    p_read = sub.add_parser("read", parents=[common], help="Read full text of 1+ public X posts via free official oEmbed (no key needed)")
    p_read.add_argument("urls", nargs="*", help="One or more x.com / twitter.com status URLs")
    p_read.add_argument("--from-stdin", action="store_true", help="Extract all X post URLs from stdin and batch-read")
    p_read.add_argument("--no-cache", action="store_true")

    p_plan = sub.add_parser("plan", parents=[common], help="Generate zero-key web search queries targeting public X posts")
    p_plan.add_argument("query")
    p_plan.add_argument("--author", default=None)
    p_plan.add_argument("--since", default=None)
    p_plan.add_argument("--until", default=None)
    p_plan.add_argument("--lang", default=None)
    p_plan.add_argument("--exclude", default="", help="Comma-separated keywords to exclude")

    p_cfg = sub.add_parser("config", parents=[common], help="Save or inspect masked free API keys in ~/.config/muse-x-search/config.json")
    p_cfg.add_argument("--tavily-key", default=None)
    p_cfg.add_argument("--exa-key", default=None)
    p_cfg.add_argument("--clear", choices=("tavily", "exa", "all"), default=None)

    sub.add_parser("quota", parents=[common], help="Show monthly free-tier credit usage and cache stats")

    p_clr = sub.add_parser("cache-clear", parents=[common], help="Clear cached searches and oEmbed records")
    p_clr.add_argument("--expired-only", action="store_true")

    p_doc = sub.add_parser("doctor", parents=[common], help="Check SQLite cache, configured free providers, and live X oEmbed")
    p_doc.add_argument("--offline", action="store_true", help="Skip live network check")

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass

    parser = build_parser()
    args = parser.parse_args(argv)
    engine = XSearchEngine(cache_dir=args.cache_dir, config_file=args.config_file)

    try:
        cmd = args.command
        if cmd == "search":
            result = engine.search(
                args.query,
                provider=args.provider,
                author=args.author,
                time_range=args.time_range,
                since=args.since,
                until=args.until,
                lang=args.lang,
                max_results=args.max,
                depth=args.depth,
                posts_only=not args.include_profiles,
                enrich=not args.no_enrich,
                use_cache=not args.no_cache,
                monthly_limit=args.monthly_limit,
            )
        elif cmd == "read":
            urls = list(args.urls)
            if args.from_stdin:
                extracted = extract_x_post_urls(sys.stdin.read())
                urls.extend(item["canonical_url"] for item in extracted)
            if not urls:
                raise ValueError("Provide at least one X post URL or pass --from-stdin.")
            if len(urls) == 1 and not args.from_stdin:
                result = engine.read_post(urls[0], use_cache=not args.no_cache)
            else:
                result = engine.read_many(urls, use_cache=not args.no_cache)
        elif cmd == "plan":
            excludes = [t.strip() for t in args.exclude.split(",") if t.strip()]
            result = build_query_plan(
                args.query,
                author=args.author,
                since=args.since,
                until=args.until,
                lang=args.lang,
                exclude=excludes,
            )
        elif cmd == "config":
            cfg = load_config(engine.config_file)
            changed = False
            if args.clear:
                if args.clear in ("tavily", "all"):
                    cfg.pop("tavily_api_key", None)
                    changed = True
                if args.clear in ("exa", "all"):
                    cfg.pop("exa_api_key", None)
                    changed = True
            if args.tavily_key:
                cfg["tavily_api_key"] = args.tavily_key.strip()
                changed = True
            if args.exa_key:
                cfg["exa_api_key"] = args.exa_key.strip()
                changed = True
            if changed:
                save_config(engine.config_file, cfg)
            result = {
                "config_file": str(engine.config_file),
                "updated": changed,
                "tavily_api_key": mask_key(cfg.get("tavily_api_key") or os.environ.get("TAVILY_API_KEY")),
                "exa_api_key": mask_key(cfg.get("exa_api_key") or os.environ.get("EXA_API_KEY")),
            }
        elif cmd == "quota":
            result = engine.cache.quota_summary()
        elif cmd == "cache-clear":
            result = engine.cache.clear(expired_only=args.expired_only)
        elif cmd == "doctor":
            result = engine.doctor(live_check=not args.offline)
        else:
            parser.error(f"Unknown command: {cmd}")
            return 2

        if args.json or cmd in ("config", "quota", "cache-clear", "doctor", "plan"):
            print(json.dumps(result, indent=2, ensure_ascii=False))
        else:
            print(format_markdown(result))
        return 0
    except Exception as exc:
        err = {"error": type(exc).__name__, "message": str(exc)}
        if args.json:
            print(json.dumps(err, indent=2, ensure_ascii=False), file=sys.stderr)
        else:
            print(f"Error ({type(exc).__name__}): {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
