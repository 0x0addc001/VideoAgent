# Daily AI Morning Brief

Automated 6:00 a.m. episode: fetch AI news, edit a 5-minute script, narrate with
Edge TTS male voice, render a paper agenda, authors, abstracts, method/experiment figures and
burned-in captions, and write the MP4 to `~/Downloads/VideoAgentNews`. YouTube upload is off by default.

## Output

`~/Downloads/VideoAgentNews/YYYY-MM-DD/`

- `AI-Morning-Brief-YYYY-MM-DD.mp4` — 1920×1080, ~5 minutes
- `captions.srt` — narration captions for YouTube
- `sources.json` — selected stories with the exact source links
- `description.txt` — ready-to-paste YouTube description
- `script.json`, `candidates.json`, `work/` — script, fetched candidates and assets

## Manual run

```bash
cd ~/Documents/GitHub/0x0addc001/VideoAgent
uv run --with httpx --with feedparser --with beautifulsoup4 --with edge-tts \
  python automation/daily-ai-news/pipeline.py --date "$(date +%F)"
```

Useful flags: `--stories 3`, `--skip-video`, `--no-upload`, `--privacy unlisted`,
`--target-seconds 300`.

## YouTube (one-time)

1. Google Cloud Console → enable **YouTube Data API v3**.
2. OAuth consent screen → External → add your Google account as a Test user.
3. Create an OAuth client ID of type **Desktop app**; download JSON.
4. Save it and authorize once:

```bash
mkdir -p ~/.config/videoagent
mv ~/Downloads/client_secret_*.json ~/.config/videoagent/youtube-client.json
uv run --with google-api-python-client --with google-auth-oauthlib \
  python scripts/upload-youtube.py --auth-only
```

Open the printed URL and approve. The token is stored at
`~/.config/videoagent/youtube-token.json` with mode 600.

After that, set `DAILY_NEWS_UPLOAD=1` to let the daily run upload each episode
as **unlisted** and write `youtube-url.txt` in the episode directory. Leave it
unset for local-only output.

## Schedule

The launchd job runs at 06:00 local time:

```bash
cp automation/daily-ai-news/com.videoagent.daily-ai-news.plist ~/Library/LaunchAgents/
launchctl bootout gui/$(id -u) ~/Library/LaunchAgents/com.videoagent.daily-ai-news.plist 2>/dev/null || true
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.videoagent.daily-ai-news.plist
launchctl print gui/$(id -u)/com.videoagent.daily-ai-news | head
```

Logs: `~/Library/Logs/videoagent-daily-ai-news.log`.

If the Mac is asleep at 06:00, launchd runs the job on the next wake; if it was
powered off, it does not backfill the missed day.

## Sources

- arXiv cs.AI / cs.LG / cs.CL, submitted in the last 24 hours
- If arXiv has no new submissions (weekend/holiday), the newest 24-hour
  submission batch is used and the fallback is logged

The editor model is the same DashScope-compatible LLM configured in
`services/api/.env`. Links are validated against the fetched candidate set; the
model cannot invent a URL silently.

## Notes

- There is no host portrait in the video; the format is pure whiteboard.
- Captions are burned into the bottom band; `captions.srt` is also available.
- Cost per episode is one LLM call plus Edge TTS; no paid video model is used.
