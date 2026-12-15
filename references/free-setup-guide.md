# Free-Tier Setup Guide (Zero Cost, No Credit Card)

`muse-x-search` works immediately with **zero API keys** (for reading any public X post URL via official oEmbed and running guided zero-key searches with Meta Muse's built-in web search).

To unlock **one-step automated keyword search with time-range filtering**, configure one of the free, no-credit-card search providers below:

---

## Option 1: Tavily Free Tier (Recommended — 1,000 Credits / Month)

1. Visit https://app.tavily.com and sign up (no credit card required for the free Researcher tier).
2. Copy your API key (starts with `tvly-...`).
3. On Meta Muse's cloud VM, save it into the permission-restricted config file (`chmod 600`):
   ```bash
   python3 ~/.config/muse/skills/muse-x-search/scripts/xsearch.py config --tavily-key "tvly-YOUR_KEY"
   ```
   Or set environment variable `TAVILY_API_KEY`.
4. Verify:
   ```bash
   python3 ~/.config/muse/skills/muse-x-search/scripts/xsearch.py doctor --json
   ```

**Why Tavily works well here**:
- Native `include_domains: ["x.com", "twitter.com"]` filtering;
- Native `time_range` (`day`, `week`, `month`, `year`) and `start_date` / `end_date` filters;
- `basic` search depth uses only **1 credit per query**, plus `muse-x-search` caches identical queries for 6 hours and enforces a default safety ceiling of 950 credits/month.

---

## Option 2: Exa Free Tier (Alternative — $10 Free Credits / Month)

1. Visit https://dashboard.exa.ai and create a free account.
2. Generate an API key.
3. Save it securely:
   ```bash
   python3 ~/.config/muse/skills/muse-x-search/scripts/xsearch.py config --exa-key "YOUR_EXA_KEY"
   ```
   Or set environment variable `EXA_API_KEY`.

---

## Option 3: Zero-Key Mode (No Sign-Up At All)

- Reading any public X post URL (`xsearch.py read <url>`) uses **X's official public oEmbed endpoint** (`publish.x.com/oembed`), which requires **no key and no account**.
- Searching without a key automatically falls back to `xsearch.py plan`, generating targeted `site:x.com/*/status` queries for Meta Muse's built-in web search, followed by batch full-text enrichment via `xsearch.py read --from-stdin`.
