#!/usr/bin/env python3
"""Comprehensive offline unit tests for muse-x-search (scripts/xsearch.py)."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import xsearch  # noqa: E402


class TestMuseXSearch(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="muse_xsearch_test_")
        self.base = Path(self.tmp.name)
        self.cache_dir = self.base / "cache"
        self.config_file = self.base / "config.json"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_url_normalization_and_extraction(self) -> None:
        p1 = xsearch.parse_x_url("https://mobile.twitter.com/OpenAI/status/1234567890?s=20&t=abc")
        self.assertEqual(p1["kind"], "post")
        self.assertEqual(p1["handle"], "OpenAI")
        self.assertEqual(p1["post_id"], "1234567890")
        self.assertEqual(p1["canonical_url"], "https://x.com/OpenAI/status/1234567890")

        p2 = xsearch.parse_x_url("https://x.com/hashtag/MetaMuse")
        self.assertEqual(p2["kind"], "other")

        p3 = xsearch.parse_x_url("https://x.com/karpathy")
        self.assertEqual(p3["kind"], "profile")
        self.assertEqual(p3["handle"], "karpathy")

        mixed_text = """
        Check out https://twitter.com/jack/status/20?ref_src=twsrc
        duplicate: https://x.com/jack/status/20
        another: https://fxtwitter.com/karpathy/status/999888777
        noise: https://x.com/explore
        """
        extracted = xsearch.extract_x_post_urls(mixed_text)
        self.assertEqual([e["post_id"] for e in extracted], ["20", "999888777"])

    def test_oembed_html_parsing_cjk_and_links(self) -> None:
        sample = {
            "url": "https://x.com/alice_dev/status/1888888888888888888",
            "author_name": "Alice &amp; Co",
            "author_url": "https://x.com/alice_dev",
            "html": (
                '<blockquote class="twitter-tweet">'
                '<p lang="zh" dir="ltr">测试 Meta Muse 长期记忆技能！<br><br>'
                '开源地址：<a href="https://t.co/demo123">github.com/Nickmao6</a></p>'
                '&mdash; Alice (@alice_dev) '
                '<a href="https://x.com/alice_dev/status/1888888888888888888">December 15, 2026</a>'
                "</blockquote>"
            ),
        }
        parsed = xsearch.parse_oembed_payload(sample)
        self.assertEqual(parsed["author_name"], "Alice & Co")
        self.assertEqual(parsed["author_handle"], "@alice_dev")
        self.assertEqual(parsed["lang"], "zh")
        self.assertEqual(parsed["published_date"], "2026-12-15")
        self.assertIn("测试 Meta Muse 长期记忆技能！", parsed["text"])
        self.assertIn("\n", parsed["text"])
        self.assertEqual(len(parsed["links"]), 1)
        self.assertEqual(parsed["links"][0]["href"], "https://t.co/demo123")

    def test_tavily_search_dedup_oembed_enrichment_and_caching(self) -> None:
        xsearch.save_config(self.config_file, {"tavily_api_key": "tvly-test-key-123456"})
        calls: List[Dict[str, Any]] = []

        def fake_http(
            url: str,
            *,
            method: str = "GET",
            headers: Optional[Dict[str, str]] = None,
            body: Optional[Dict[str, Any]] = None,
            timeout: int = 15,
        ) -> Dict[str, Any]:
            calls.append({"url": url, "method": method, "headers": headers, "body": body})
            if url == xsearch.TAVILY_ENDPOINT:
                return {
                    "results": [
                        {
                            "url": "https://twitter.com/alice/status/1001?s=20",
                            "title": "Alice on X",
                            "content": "Short truncated snippet...",
                            "score": 0.92,
                        },
                        {
                            # Duplicate of post 1001 on x.com
                            "url": "https://x.com/alice/status/1001",
                            "title": "Alice on X duplicate",
                            "content": "Duplicate snippet",
                            "score": 0.90,
                        },
                        {
                            # Non-post noise URL
                            "url": "https://x.com/hashtag/MetaMuse",
                            "title": "Hashtag page",
                            "content": "Noise",
                            "score": 0.85,
                        },
                        {
                            # Post whose oEmbed fails (404/deleted) -> should fall back to snippet
                            "url": "https://x.com/bob/status/2002",
                            "title": "Bob on X",
                            "content": "Fallback snippet for Bob's post",
                            "score": 0.80,
                        },
                    ]
                }
            if "1001" in url:
                return {
                    "url": "https://x.com/alice/status/1001",
                    "author_name": "Alice",
                    "author_url": "https://x.com/alice",
                    "html": (
                        '<blockquote class="twitter-tweet">'
                        '<p lang="en">Full enriched text for Meta Muse discussion!</p>'
                        '&mdash; Alice (@alice) <a href="https://x.com/alice/status/1001">December 10, 2026</a>'
                        "</blockquote>"
                    ),
                }
            raise RuntimeError("HTTP 404 Not Found")

        engine = xsearch.XSearchEngine(
            cache_dir=self.cache_dir, config_file=self.config_file, http_fn=fake_http
        )
        res = engine.search("Meta Muse", time_range="week", max_results=5)
        self.assertEqual(res["mode"], "free_api")
        self.assertEqual(res["provider"], "tavily")
        self.assertFalse(res["cached"])
        self.assertEqual(res["count"], 2)

        # Verify Tavily request structure
        tavily_call = calls[0]
        self.assertEqual(tavily_call["headers"]["Authorization"], "Bearer tvly-test-key-123456")
        self.assertEqual(tavily_call["body"]["include_domains"], ["x.com", "twitter.com"])
        self.assertEqual(tavily_call["body"]["time_range"], "week")

        # Post 1 enriched cleanly; Post 2 gracefully fell back to snippet
        self.assertTrue(res["results"][0]["enriched"])
        self.assertEqual(res["results"][0]["text"], "Full enriched text for Meta Muse discussion!")
        self.assertEqual(res["results"][0]["published_date"], "2026-12-10")
        self.assertFalse(res["results"][1]["enriched"])
        self.assertEqual(res["results"][1]["text"], "Fallback snippet for Bob's post")

        # Second identical search must hit SQLite cache with ZERO new HTTP calls
        call_count_before = len(calls)
        res_cached = engine.search("Meta Muse", time_range="week", max_results=5)
        self.assertTrue(res_cached["cached"])
        self.assertEqual(len(calls), call_count_before)
        self.assertEqual(engine.cache.get_monthly_credits("tavily"), 1)

    def test_exa_provider_and_monthly_quota_guard(self) -> None:
        xsearch.save_config(self.config_file, {"exa_api_key": "exa-test-key-999999"})
        seen_headers: Dict[str, str] = {}

        def fake_http(
            url: str,
            *,
            method: str = "GET",
            headers: Optional[Dict[str, str]] = None,
            body: Optional[Dict[str, Any]] = None,
            timeout: int = 15,
        ) -> Dict[str, Any]:
            if headers:
                seen_headers.update(headers)
            return {
                "results": [
                    {
                        "url": "https://x.com/dev/status/3003",
                        "title": "Dev tweet",
                        "text": "Exa indexed tweet content",
                        "publishedDate": "2026-12-14T10:00:00Z",
                    }
                ]
            }

        engine = xsearch.XSearchEngine(
            cache_dir=self.cache_dir, config_file=self.config_file, http_fn=fake_http
        )
        res = engine.search("agent skills", provider="exa", since="2026-12-01", enrich=False, monthly_limit=1)
        self.assertEqual(res["provider"], "exa")
        self.assertEqual(seen_headers.get("x-api-key"), "exa-test-key-999999")
        self.assertEqual(res["count"], 1)

        # Next uncached request exceeds monthly_limit=1 and must be blocked
        with self.assertRaises(RuntimeError):
            engine.search("another query", provider="exa", enrich=False, use_cache=False, monthly_limit=1)

    def test_zero_key_graceful_fallback(self) -> None:
        engine = xsearch.XSearchEngine(cache_dir=self.cache_dir, config_file=self.config_file)
        # Ensure env vars do not interfere during this test
        old_t = xsearch.os.environ.pop("TAVILY_API_KEY", None)
        old_e = xsearch.os.environ.pop("EXA_API_KEY", None)
        try:
            res = engine.search("Meta Muse 技能", author="@karpathy", since="2026-11-01")
        finally:
            if old_t is not None:
                xsearch.os.environ["TAVILY_API_KEY"] = old_t
            if old_e is not None:
                xsearch.os.environ["EXA_API_KEY"] = old_e

        self.assertEqual(res["mode"], "zero_key_fallback")
        queries = res["query_plan"]["queries"]
        self.assertTrue(any("site:x.com/karpathy/status" in q["query"] for q in queries))
        self.assertTrue(any("after:2026-11-01" in q["query"] for q in queries))

    def test_cli_end_to_end_offline(self) -> None:
        cmd_base = [
            sys.executable,
            str(SCRIPTS_DIR / "xsearch.py"),
            "--cache-dir",
            str(self.cache_dir),
            "--config-file",
            str(self.config_file),
            "--json",
        ]

        p_plan = subprocess.run(
            cmd_base + ["plan", "Meta Muse 评测", "--lang", "zh"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        plan = json.loads(p_plan.stdout)
        self.assertTrue(len(plan["queries"]) >= 2)

        p_cfg = subprocess.run(
            cmd_base + ["config", "--tavily-key", "tvly-secret-abcdef123456"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        cfg = json.loads(p_cfg.stdout)
        self.assertTrue(cfg["updated"])
        # Key must be masked in stdout, never echoed in full
        self.assertNotIn("abcdef123456", p_cfg.stdout)
        self.assertIn("tvly-s...", cfg["tavily_api_key"])

        p_doc = subprocess.run(
            cmd_base + ["doctor", "--offline"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        doc = json.loads(p_doc.stdout)
        self.assertTrue(doc["healthy"])

        # Test trailing --json flag after subcommand as well
        p_plan_trailing = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "xsearch.py"),
                "--cache-dir",
                str(self.cache_dir),
                "--config-file",
                str(self.config_file),
                "plan",
                "Meta Muse",
                "--json",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        self.assertIn("queries", json.loads(p_plan_trailing.stdout))

        p_quota = subprocess.run(
            cmd_base + ["quota"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        quota = json.loads(p_quota.stdout)
        self.assertEqual(quota["free_tier_limits"]["tavily_official_free"], 1000)


if __name__ == "__main__":
    unittest.main(verbosity=2)
