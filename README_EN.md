# muse-x-search

English | [简体中文](README.md)

A **zero-cost, no-credit-card, strictly compliant X (Twitter) public search and full-post reader Skill** for **Meta Muse** (following the open Agent Skills / `SKILL.md` specification).

**Zero third-party dependencies** (Python 3.9+ standard library only). No scraping hacks or anti-bot bypasses—combines free-tier web search APIs (Tavily 1,000 credits/mo or Exa $10/mo free tier) or zero-key query planning with **X's official unauthenticated oEmbed endpoint (`publish.x.com/oembed`)**, backed by persistent SQLite caching and monthly free-tier quota guardrails.

---

## Key Features

- **Works Immediately with Zero API Keys**:
  - `read`: Fetches complete, untruncated text, author name/handle, language, embedded links, and publish date for any public X post URL via X's official `publish.x.com/oembed` endpoint. Supports batch extraction via `--from-stdin`.
  - `plan` & automatic zero-key fallback: Generates targeted `site:x.com/*/status` queries for Meta Muse's built-in web search, then enriches collected URLs via official oEmbed.
- **Optional Free-Tier Search APIs (No Credit Card)**:
  - **Tavily Free Tier** (1,000 credits/month) with `include_domains: ["x.com", "twitter.com"]` and `time_range` / date filtering.
  - **Exa Free Tier** ($10 free credits/month) as a secondary free provider.
- **Strict Normalization & Deduplication**: Canonicalizes `x.com` / `twitter.com` / `mobile.x.com` / tracking-parameter variants and deduplicates by `post_id` while filtering out non-post noise (`/hashtag/`, `/explore`, etc.).
- **Local SQLite Cache & Quota Guard**: Caches search responses (6h) and oEmbed posts (7d) in `~/x-search-cache/cache.sqlite` to preserve free credits and avoid oEmbed rate limits.

---

## Quick Install on Meta Muse

### Option 1: Ask Meta Muse Directly
> Please install and enable my zero-cost X search skill `muse-x-search`:
> 1. Clone `https://github.com/Nickmao6/muse-x-search` to `~/.config/muse/skills/muse-x-search`
> 2. Run `bash ~/.config/muse/skills/muse-x-search/scripts/install_to_muse.sh`
> 3. Read `SKILL.md` and use this workflow whenever I ask to search X/Twitter topics, track public X authors, or read/summarize X post URLs.

### Option 2: Shell Install on the Cloud VM
```bash
git clone https://github.com/Nickmao6/muse-x-search.git ~/.config/muse/skills/muse-x-search
bash ~/.config/muse/skills/muse-x-search/scripts/install_to_muse.sh
```

### Optional: Add a Free Tavily Key (1,000 Searches/Month, No Credit Card)
```bash
python3 ~/.config/muse/skills/muse-x-search/scripts/xsearch.py config --tavily-key "tvly-YOUR_KEY"
```

---

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```

---

## License

[MIT License](LICENSE)
