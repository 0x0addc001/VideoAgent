# 每日 AI 晨会视频

每天 06:00 自动抓取 AI 新闻，生成一条约 5 分钟的英文白板讲解视频，主持人使用固定立绘，选题附带真实链接。

## 流水线

1. **抓取**：arXiv `cs.AI` / `cs.LG` / `cs.CL` 最新论文，OpenAI News、Anthropic News、Google DeepMind、Hugging Face、TechCrunch AI 的 RSS/页面。
2. **编辑**：调用 `services/api/.env` 中配置的 DashScope 兼容 LLM，选出 5 条，写 650–720 词口播稿；所有 URL 必须来自抓取候选集。
3. **配音**：Edge TTS `en-US-AndrewNeural` 男声；每个讲解节拍单独生成音频和 SRT，画面与声音逐拍对齐。
4. **白板**：Chrome headless 渲染 1920×1080 白板页，包含标题、逐条出现的要点、新闻/论文配图、来源域名和动态主持人立绘。
5. **合成**：FFmpeg 拼接分段，输出 1080p MP4，并保留 `captions.srt`、`description.txt`、`sources.json`。
6. **发布**：默认只写入 `~/Downloads/VideoAgentNews`；需要时再开启 YouTube 上传。

## 运行

```bash
cd ~/Documents/GitHub/0x0addc001/VideoAgent
uv run --with httpx --with feedparser --with beautifulsoup4 --with edge-tts \
  python automation/daily-ai-news/pipeline.py --date "$(date +%F)"
```

输出目录：`~/Downloads/VideoAgentNews/YYYY-MM-DD/`。

## 定时

launchd 任务 `com.videoagent.daily-ai-news` 每天 06:00 运行 `run-daily.sh`。Mac 睡眠时会在下次唤醒执行；关机不会补跑。

```bash
cp automation/daily-ai-news/com.videoagent.daily-ai-news.plist ~/Library/LaunchAgents/
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.videoagent.daily-ai-news.plist
```

日志：`~/Library/Logs/videoagent-daily-ai-news.log`。

## YouTube

需要一次性 OAuth：

```bash
uv run --with google-api-python-client --with google-auth-oauthlib \
  python scripts/upload-youtube.py --auth-only
```

在 Google Cloud 创建 Desktop-app OAuth client，启用 YouTube Data API v3，把 JSON 放到 `~/.config/videoagent/youtube-client.json`，再完成授权。Token 保存在 `~/.config/videoagent/youtube-token.json`，不会进入仓库。

## 限制

- 主持人立绘会做轻微呼吸/摆动，但不做口型同步。
- 开启自动上传后默认 unlisted，确认后再改 public。
- 不把字幕烧进白板；上传 `captions.srt` 或使用 YouTube 自动字幕。
- 每期成本为一次 LLM 调用和 Edge TTS，不调用付费视频模型。
