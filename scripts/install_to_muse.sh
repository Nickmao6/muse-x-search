#!/usr/bin/env bash
set -euo pipefail

# Install muse-x-search into Meta Muse's persistent home directory
# and verify official X oEmbed connectivity and SQLite cache.

REPO_URL="${MUSE_X_SEARCH_REPO:-https://github.com/Nickmao6/muse-x-search.git}"
SKILL_NAME="muse-x-search"
TARGET_DIR="${MUSE_SKILL_DIR:-$HOME/.config/muse/skills/$SKILL_NAME}"
CACHE_DIR="${MUSE_X_SEARCH_CACHE_DIR:-$HOME/x-search-cache}"

echo "==> Installing $SKILL_NAME to $TARGET_DIR"
mkdir -p "$(dirname "$TARGET_DIR")"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOCAL_REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

if [ -f "$LOCAL_REPO_ROOT/SKILL.md" ] && [ -f "$LOCAL_REPO_ROOT/scripts/xsearch.py" ]; then
  if [ "$(cd "$LOCAL_REPO_ROOT" && pwd)" != "$(mkdir -p "$TARGET_DIR" && cd "$TARGET_DIR" && pwd)" ]; then
    rm -rf "$TARGET_DIR"
    cp -R "$LOCAL_REPO_ROOT" "$TARGET_DIR"
  fi
else
  if [ -d "$TARGET_DIR/.git" ]; then
    git -C "$TARGET_DIR" pull --ff-only
  else
    git clone "$REPO_URL" "$TARGET_DIR"
  fi
fi

chmod +x "$TARGET_DIR/scripts/xsearch.py" "$TARGET_DIR/scripts/install_to_muse.sh"

# Optional symlink for runtimes that scan ~/.agents/skills
if [ -d "$HOME/.agents/skills" ] && [ ! -e "$HOME/.agents/skills/$SKILL_NAME" ]; then
  ln -s "$TARGET_DIR" "$HOME/.agents/skills/$SKILL_NAME" || true
fi

echo "==> Running diagnostics (SQLite cache + live official X oEmbed check)"
python3 "$TARGET_DIR/scripts/xsearch.py" --cache-dir "$CACHE_DIR" doctor --json

echo ""
echo "Done! muse-x-search is ready."
echo "  Skill path : $TARGET_DIR/SKILL.md"
echo "  Cache path : $CACHE_DIR"
echo "  CLI tool   : python3 $TARGET_DIR/scripts/xsearch.py --help"
echo ""
echo "Optional (recommended): add a free, no-credit-card Tavily API key (1,000 searches/mo):"
echo "  python3 $TARGET_DIR/scripts/xsearch.py config --tavily-key \"tvly-YOUR_KEY\""
