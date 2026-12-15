# X Search Recipes & Prompt Patterns

Practical recipes for getting higher-signal results from free web-indexed X search.

---

## 1. Track Product or Tech Discussions (Recent Week)
```bash
$XSEARCH search "Meta Muse skill" --time-range week --max 8
```

## 2. Search Posts by a Specific Public Author
```bash
$XSEARCH search "agent memory" --author karpathy --max 6
```

## 3. Chinese Topic Monitoring
Combine concise Chinese terms with core English product/project names for best recall:
```bash
$XSEARCH search "Meta Muse 技能 体验" --time-range month --max 8
```

## 4. Zero-Key Guided Workflow (No API Key Needed)
1. Plan targeted queries:
   ```bash
   $XSEARCH plan "Meta Muse long term memory" --since 2026-11-01 --json
   ```
2. Run the returned queries using Meta Muse's built-in web search.
3. Pipe raw results (or URLs) to batch-read full posts via official X oEmbed:
   ```bash
   cat search_results.txt | $XSEARCH read --from-stdin --json
   ```

## 5. Inspect Quota & Cache Efficiency
```bash
$XSEARCH quota --json
```

## 6. Known Limitations of Free Web-Index Search
- **Latency**: Posts published within the last few minutes usually are not indexed yet.
- **Protected / Private Accounts**: Never indexed and not returned by oEmbed.
- **Metrics**: Official oEmbed returns full post text, author, date, and links, but does not include live like/repost/view counts (those require paid X API v2 pay-per-use).
