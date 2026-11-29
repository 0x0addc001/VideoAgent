#!/usr/bin/env bash
set -euo pipefail

REPO="/Users/jerryli/Documents/GitHub/0x0addc001/VideoAgent"
DATE="$(date +%F)"
OUT="$HOME/Downloads/VideoAgentNews/$DATE"
LOG="$HOME/Library/Logs/videoagent-daily-ai-news.log"
UV="$HOME/.local/bin/uv"

export PATH="$HOME/.local/bin:$HOME/homebrew/bin:/Applications/Google Chrome.app/Contents/MacOS:$PATH"
mkdir -p "$OUT" "$(dirname "$LOG")"
cd "$REPO"

echo "=== $(date '+%F %T') daily AI brief $DATE ===" >> "$LOG"
"$UV" run \
  --with httpx --with feedparser --with beautifulsoup4 --with edge-tts \
  python automation/daily-ai-news/pipeline.py \
  --date "$DATE" \
  --out "$OUT" \
  --stories 5 \
  --target-seconds 300 >> "$LOG" 2>&1
echo "=== $(date '+%F %T') done ===" >> "$LOG"
