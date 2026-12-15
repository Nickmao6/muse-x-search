---
name: muse-x-search
description: Zero-cost, compliant X (Twitter) public keyword search and full-post reader for Meta Muse. Combines free-tier web search APIs (Tavily 1,000 credits/mo or Exa free tier, no credit card) or zero-key query planning with X's official unauthenticated oEmbed API (publish.x.com/oembed) to retrieve full post text, authors, dates, and canonical links with local SQLite caching and quota protection. Use whenever the user asks to search X/Twitter keywords, track public discussions or authors on X, or read/summarize/translate X post URLs.
license: MIT
compatibility: Meta Muse cloud VM (Linux with Python 3.9+ standard library; zero pip dependencies). Works immediately in zero-key mode for reading posts and guided search; add a free Tavily or Exa key for one-shot automated search.
metadata:
  version: "1.0.0"
  author: "Nickmao6"
  cache_default: "~/x-search-cache"
  config_default: "~/.config/muse-x-search/config.json"
---

# Muse X Search — Zero-Cost Compliant X Search & Reader Skill

Search publicly indexed X (Twitter) posts and read full post contents on Meta Muse **without paid X API plans, scraping hacks, or anti-bot bypasses**.

---

## 1. Script Location & First-Time Health Check

Run `scripts/xsearch.py` relative to this skill directory (commonly `~/.config/muse/skills/muse-x-search/scripts/xsearch.py`). Let:

```bash
XSEARCH="python3 <path-to-skill>/scripts/xsearch.py"
```

Check environment, live official X oEmbed connectivity, and configured free providers:

```bash
$XSEARCH doctor --json
```

---

## 2. Core Workflows

### Workflow A: Read One or More Public X Post URLs (Always Free, Zero API Key)
Whenever the user pastes X/Twitter status URLs (to read, translate, fact-check, or summarize):

```bash
$XSEARCH read "https://x.com/<user>/status/<id>" --json
```

For multiple URLs or raw text containing mixed links, pipe directly via `--from-stdin`:

```bash
printf '%s\n' "<text containing x.com or twitter.com links>" | $XSEARCH read --from-stdin --json
```

This uses X's official documented oEmbed endpoint (`publish.x.com/oembed`), normalizes URLs, deduplicates by `post_id`, and caches results locally for 7 days to stay respectful of rate limits.

---

### Workflow B: Keyword / Topic / Author Search on X

Run the unified search command first:

```bash
$XSEARCH search "<keywords>" \
  --max 8 \
  --time-range week \
  --json
```

Optional filters:
- `--author <handle>` (e.g., `--author karpathy`)
- `--time-range day|week|month|year` or `--since YYYY-MM-DD --until YYYY-MM-DD`
- `--lang zh|en|ja`
- `--depth basic` (default, 1 Tavily credit) or `--depth advanced` (2 credits)
- `--no-enrich` (faster, snippets only) / `--no-cache` (force fresh search)

#### Handling the Two Return Modes
1. **`mode: "free_api"` (Tavily or Exa configured)**:
   - Results are already deduplicated by `post_id` and enriched with full post text via official X oEmbed.
   - Present a clean synthesis with author handles, publish dates, key points, and clickable canonical `https://x.com/...` links.
2. **`mode: "zero_key_fallback"` (No free API key configured yet)**:
   - Do **not** fail or tell the user it cannot be done.
   - Take the returned `query_plan.queries` (e.g., `site:x.com/*/status <keywords>`), run them using **Meta Muse's built-in web search**, collect any returned `x.com` / `twitter.com` status URLs, and pipe them into:
     ```bash
     printf '%s\n' "<collected URLs or snippets>" | $XSEARCH read --from-stdin --json
     ```
   - Summarize the enriched full posts for the user.
   - Optionally mention once that adding a free, no-credit-card Tavily key (`1,000 credits/mo`, see `references/free-setup-guide.md`) makes future searches one-step and adds time-range filtering.

---

## 3. Quota Discipline & Cache Hygiene

- Searches are cached in `~/x-search-cache/cache.sqlite` for **6 hours**, and oEmbed posts for **7 days**.
- Keep `--depth basic` (1 credit) and `--max 8` as defaults so 1,000 free monthly Tavily credits last for hundreds of research sessions.
- Inspect usage anytime:
  ```bash
  $XSEARCH quota --json
  ```

---

## 4. Configuring a Free API Key Safely

If the user provides a free Tavily or Exa key, store it **only** in the permission-restricted config file (`~/.config/muse-x-search/config.json`, `chmod 600`) or environment variables—**never** write API keys into `~/MEMORY.md`, `~/memory-vault/`, or chat logs:

```bash
$XSEARCH config --tavily-key "<key>" --json
# or
$XSEARCH config --exa-key "<key>" --json
```

---

## 5. Honest Scope, Compliance & Optional Memory Integration

- **Strict Compliance**: Only use documented public search APIs, Meta Muse's built-in web search, and X's official `publish.x.com/oembed` endpoint. Never attempt to bypass X login walls, scrape private accounts, spoof cookies, or defeat CAPTCHAs.
- **Transparent Coverage Caveat**: Free web-index search reflects publicly indexed X posts. Posts published in the last few minutes, protected accounts, or low-visibility replies may not appear in search indexes. State this plainly when results are sparse.
- **Optional Long-Term Memory Synergy**: If `muse-memory-vault` is installed and the user wants to keep key findings or recurring topics/authors to watch, distill the takeaway (without raw dumps) into `~/memory-vault/`.
