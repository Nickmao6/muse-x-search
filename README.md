# muse-x-search

[English Documentation](README_EN.md) | 简体中文

为 **Meta Muse** 打造的**零成本、免绑卡、100% 合法合规的 X (Twitter) 公开关键词搜索与推文全文读取 Skill**（遵循开放 Agent Skills / `SKILL.md` 标准）。

**零第三方依赖**（纯 Python 3.9+ 标准库），不绕登录墙、不碰反爬黑灰产，采用「**免费公开网页搜索索引 + X 官方免认证 oEmbed 正文补全 + SQLite 本地缓存与额度护栏**」架构，既支持**完全零 Key 开箱即用**，也支持接入免费免绑卡的 Tavily（1,000 次/月）或 Exa（$10/月）实现一步到位的高精度时间范围筛选检索。

---

## 核心特性

- **零 Key 立刻能用**：
  - **单帖/批量读全文 (`read`)**：直接调用 X 官方文档化的公开端点 `publish.x.com/oembed`（免认证、完全免费），输入一条或一段包含多个 `x.com` / `twitter.com` 链接的文本，自动规范化 URL、按 `post_id` 去重，还原**完整未截断的正文、作者名、handle、语言、链接和发布日期**。
  - **无 Key 引导搜索 (`plan` / 自动降级)**：即使未配置任何搜索 API Key，`search` 也会优雅降级生成高命中率 `site:x.com/*/status` 查询方案，由 Meta Muse 用内置网页搜索抓出链接后，再通过 `read --from-stdin` 免费批量补全正文。
- **免费免绑卡 API 一键提效（推荐）**：
  - 支持 **Tavily 免费版（1,000 credits/月，无需信用卡）**：精准 `include_domains: ["x.com", "twitter.com"]` + `time_range`（`day` / `week` / `month` / `year`）和日期筛选；
  - 支持 **Exa 免费版（每月 $10 免费额度，无需信用卡）**作为备用免费池。
- **两阶段流水线（Search → Official oEmbed Enrich）**：
  - 彻底解决普通搜索引擎摘要只显示半截话、混杂 `/hashtag/` 噪音和 `twitter.com` / `x.com` 重复链接的痛点。
- **本地 SQLite 缓存 + 免费额度账本**：
  - 持久化缓存到 `~/x-search-cache/cache.sqlite`（搜索缓存 6 小时，oEmbed 推文缓存 7 天），避免重复搜索浪费免费额度，也遵守 X oEmbed 官方缓存最佳实践避免 429 限流；
  - 内置月度用量统计与软上限保护（默认 Tavily 950/1,000 credits），不超免费额度。
- **可联动长期记忆**：
  - 可配合 [muse-memory-vault](https://github.com/Nickmao6/muse-memory-vault) 将高价值 X 讨论与行业情报沉淀进你的长期记忆库。

---

## 快速安装到 Meta Muse

### 方式 1：一句话让 Meta Muse 自己安装（最推荐）

把下面这段话直接发给 **Meta Muse**：

> 请帮我安装并启用我的免费 X 搜索技能 `muse-x-search`：
> 1. 将 `https://github.com/Nickmao6/muse-x-search` 克隆到 `~/.config/muse/skills/muse-x-search`
> 2. 运行 `bash ~/.config/muse/skills/muse-x-search/scripts/install_to_muse.sh` 完成安装与体检
> 3. 阅读其中的 `SKILL.md` 并记住：以后我让你搜 X/Twitter 关键词、追踪某位 X 作者动态，或者发给你 X 推文链接让你阅读/翻译/总结时，都按这套技能流程执行。

### 方式 2：在云电脑终端手动一键安装

```bash
git clone https://github.com/Nickmao6/muse-x-search.git ~/.config/muse/skills/muse-x-search
bash ~/.config/muse/skills/muse-x-search/scripts/install_to_muse.sh
```

### 可选进阶：配置免费 Tavily Key（强烈推荐，1 分钟搞定、无需绑卡）

1. 访问 https://app.tavily.com 注册免费账号（每月 1,000 次免费搜索，免绑卡）。
2. 复制你的 Key（`tvly-...`），运行：
   ```bash
   python3 ~/.config/muse/skills/muse-x-search/scripts/xsearch.py config --tavily-key "tvly-YOUR_KEY"
   ```
   Key 会保存在 `chmod 600` 权限保护的 `~/.config/muse-x-search/config.json` 中，绝不会写入你的记忆文件。

---

## 日常使用示例

- **直接读链接（零 Key）**：“帮我读一下并翻译这条推文：`https://x.com/jack/status/20`”
- **按关键词搜公开讨论**：“用 `muse-x-search` 搜一下 X 上这周关于 Meta Muse Skill 的公开讨论，整理 5 条重点观点和原帖链接。”
- **按作者搜**：“搜一下 `@karpathy` 在 X 上关于 agent memory 的公开帖子。”
- **查看本月免费额度**：“检查一下 `muse-x-search` 本月免费搜索额度用了多少。”

---

## CLI 命令速查

```bash
XSEARCH="python3 ~/.config/muse/skills/muse-x-search/scripts/xsearch.py"

# 体检（SQLite 缓存 + 免费渠道状态 + 官方 X oEmbed 实时连通性）
$XSEARCH doctor --json

# 零 Key 读取单条或多条公开 X 推文全文
$XSEARCH read "https://x.com/jack/status/20"
printf '%s\n' "links text..." | $XSEARCH read --from-stdin --json

# 关键词搜索（自动走 Tavily/Exa 免费 API + 官方 oEmbed 全文补全；未配 Key 自动返回零 Key 查询方案）
$XSEARCH search "Meta Muse skill" --time-range week --max 8
$XSEARCH search "agent memory" --author karpathy --since 2026-10-01 --json

# 手动生成零 Key 高精度搜索 Query 方案
$XSEARCH plan "Meta Muse 测评" --lang zh --json

# 配置免费 Key / 查看额度 / 清理缓存
$XSEARCH config --tavily-key "tvly-YOUR_KEY"
$XSEARCH quota --json
$XSEARCH cache-clear --expired-only --json
```

---

## 免费方案的客观边界（透明说明）

- **数据覆盖**：免费搜索基于公开网页搜索引擎索引，适合搜**热门讨论、大 V 发言、技术分享、产品发布和历史公开帖**；刚刚发出几分钟内的冷门新帖、私密/锁推账号不会出现在索引中。
- **互动指标**：X 官方免费 oEmbed 提供完整正文、作者、链接和发布日期，但不提供实时点赞/转发/浏览量（如需实时流与精确互动数据，需使用 X 官方 Pay-Per-Use API 或 xAI Grok `x_search`）。

---

## 运行本地测试

```bash
python3 -m unittest discover -s tests -v
```

---

## License

[MIT License](LICENSE)
