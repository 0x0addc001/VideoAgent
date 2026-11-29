#!/usr/bin/env python3
"""Daily AI morning brief: fetch -> edit -> TTS -> whiteboard -> 5 min video.

Run:
  uv run --with httpx --with feedparser --with beautifulsoup4 --with edge-tts \
    python automation/daily-ai-news/pipeline.py --date $(date +%F)
"""

from __future__ import annotations

import argparse
import asyncio
import html
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urljoin, urlparse

import feedparser
import httpx
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[2]
CHROME = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
VOICE = "en-US-AndrewNeural"
OUTPUT_ROOT = Path.home() / "Downloads" / "VideoAgentNews"
ARXIV_URL = (
    "http://export.arxiv.org/api/query?"
    "search_query=cat:cs.AI+OR+cat:cs.LG+OR+cat:cs.CL"
    "&sortBy=submittedDate&sortOrder=descending&max_results=30"
)
FEEDS = {
    "OpenAI": "https://openai.com/news/rss.xml",
    "Google DeepMind": "https://deepmind.google/blog/rss.xml",
    "Hugging Face": "https://huggingface.co/blog/feed.xml",
    "TechCrunch AI": "https://techcrunch.com/category/artificial-intelligence/feed/",
}
ANTHROPIC_URL = "https://www.anthropic.com/news"
SOURCES = ["arXiv", "OpenAI", "Anthropic", "Google DeepMind", "Hugging Face", "TechCrunch AI"]


def env_value(name: str) -> str | None:
    env_file = ROOT / "services" / "api" / ".env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            if line.startswith(f"{name}="):
                return line.split("=", 1)[1].strip()
    return os.environ.get(name)


def strip_html(value: str) -> str:
    text = re.sub(r"<[^>]+>", " ", value or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = datetime.strptime(value[:16], "%a, %d %b %Y")
        except ValueError:
            return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def add_item(items: list[dict], *, source: str, title: str, url: str, summary: str, published: datetime | None) -> None:
    title = strip_html(title)
    if not title or not url:
        return
    items.append(
        {
            "source": source,
            "title": title[:200],
            "url": url,
            "summary": strip_html(summary)[:600],
            "published": (published or datetime.now(UTC)).isoformat(),
        }
    )


def fetch_arxiv() -> list[dict]:
    items: list[dict] = []
    try:
        feed = feedparser.parse(ARXIV_URL)
        for entry in feed.entries[:12]:
            add_item(
                items,
                source="arXiv",
                title=entry.get("title", ""),
                url=entry.get("link", ""),
                summary=entry.get("summary", ""),
                published=parse_date(entry.get("published")),
            )
    except Exception as exc:
        print(f"[fetch] arXiv failed: {exc}")
    return items


def fetch_rss(name: str, url: str) -> list[dict]:
    items: list[dict] = []
    try:
        feed = feedparser.parse(url)
        for entry in feed.entries[:8]:
            add_item(
                items,
                source=name,
                title=entry.get("title", ""),
                url=entry.get("link", ""),
                summary=entry.get("summary") or entry.get("description") or "",
                published=parse_date(entry.get("published") or entry.get("updated")),
            )
    except Exception as exc:
        print(f"[fetch] {name} failed: {exc}")
    return items


def fetch_anthropic() -> list[dict]:
    items: list[dict] = []
    try:
        response = httpx.get(ANTHROPIC_URL, timeout=20, follow_redirects=True)
        response.raise_for_status()
        soup = BeautifulSoup(response.text, "html.parser")
        seen: set[str] = set()
        for anchor in soup.find_all("a", href=True):
            href = anchor["href"]
            if not href.startswith("/news/") or href in {"/news", "/news/"} or href in seen:
                continue
            title = anchor.get_text(" ", strip=True)
            if len(title) < 15:
                continue
            seen.add(href)
            add_item(
                items,
                source="Anthropic",
                title=title,
                url=urljoin(ANTHROPIC_URL, href),
                summary="",
                published=datetime.now(UTC),
            )
            if len(items) >= 6:
                break
    except Exception as exc:
        print(f"[fetch] Anthropic failed: {exc}")
    return items


def collect_items() -> list[dict]:
    items = fetch_arxiv()
    for name, url in FEEDS.items():
        items.extend(fetch_rss(name, url))
    items.extend(fetch_anthropic())
    cutoff = datetime.now(UTC) - timedelta(hours=72)
    recent = [item for item in items if (parse_date(item["published"]) or datetime.now(UTC)) >= cutoff]
    if len(recent) < 12:
        recent = items
    seen: set[str] = set()
    deduped: list[dict] = []
    for item in sorted(recent, key=lambda value: value["published"], reverse=True):
        key = re.sub(r"\W+", "", item["title"].lower())[:80]
        if key in seen:
            continue
        seen.add(key)
        deduped.append(item)
    return deduped[:40]


def call_llm(items: list[dict], date_label: str, count: int) -> dict:
    base = env_value("VIDEOAGENT_LLM_BASE_URL") or "https://dashscope.aliyuncs.com/compatible-mode/v1"
    key = env_value("VIDEOAGENT_LLM_API_KEY")
    model = env_value("VIDEOAGENT_LLM_MODEL") or "qwen-plus"
    if not key:
        raise RuntimeError("VIDEOAGENT_LLM_API_KEY is not configured")
    catalogue = "\n".join(
        f"{index + 1}. [{item['source']}] {item['title']}\n{item['url']}\n{item['summary'][:240]}"
        for index, item in enumerate(items)
    )
    prompt = f"""You are the editor of a daily AI morning brief for software engineers and technical founders.

Date: {date_label}
Pick exactly {count} genuinely important stories from the candidates below. Prefer model releases, major research results, safety/policy shifts, and infrastructure changes over minor demos.

Write a 5-minute English whiteboard briefing. Total spoken narration must be 700-760 words (about 5 minutes at 150 wpm).
Each story has exactly 3 beats. Each beat narration is 42-50 words; each bullet is at most 10 words. Keep it conversational, specific, and energetic: sound like a sharp friend explaining the news, not a press release. Use short sentences, one rhetorical question per episode, and a clear "why it matters" beat. Avoid clichés like "let's dive in".
The intro must only greet the viewer and preview the themes; never list the stories.
Never mention weekdays, time zones, or a publishing time. Use only the date label above.
Every story must use one of the exact candidate URLs below. Never invent a URL.

Return ONLY JSON with this shape:
{{
  "episode_title": "AI Morning Brief - {date_label}",
  "intro": {{"heading": "AI MORNING BRIEF", "narration": "...", "bullets": ["...", "..."]}},
  "stories": [
    {{"heading": "short whiteboard title", "source": "source name", "url": "exact candidate url",
      "beats": [
        {{"narration": "30-40 words, one spoken beat", "bullet": "max 10 words on the whiteboard"}},
        {{"narration": "30-40 words", "bullet": "max 10 words"}},
        {{"narration": "30-40 words", "bullet": "max 10 words"}}
      ]}}
  ],
  "outro": {{"heading": "That's the brief.", "narration": "...", "bullets": ["Links in the description", "..."]}}
}}

Candidates:
{catalogue}
"""
    response = httpx.post(
        f"{base.rstrip('/')}/chat/completions",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        json={
            "model": model,
            "messages": [
                {"role": "system", "content": "You are a precise news editor. Output valid JSON only."},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.4,
            "max_tokens": 4000,
        },
        timeout=120,
    )
    response.raise_for_status()
    content = response.json()["choices"][0]["message"]["content"]
    content = re.sub(r"^```(?:json)?|```$", "", content.strip(), flags=re.MULTILINE).strip()
    data = json.loads(content)
    allowed = {item["url"] for item in items}
    stories = []
    for story in data.get("stories", [])[:count]:
        if story.get("url") not in allowed:
            match = next((item for item in items if item["title"] == story.get("heading")), None)
            if match is None:
                continue
            story["url"] = match["url"]
            story["source"] = match["source"]
        stories.append(story)
    if len(stories) < count:
        for item in items:
            if len(stories) >= count:
                break
            if any(story["url"] == item["url"] for story in stories):
                continue
            stories.append(
                {
                    "heading": item["title"][:60],
                    "narration": item["summary"][:600],
                    "bullets": [item["title"][:80], item["source"]],
                    "source": item["source"],
                    "url": item["url"],
                }
            )
    for story in stories:
        story["beats"] = normalize_beats(story)
    data["stories"] = stories
    return data


def normalize_beats(story: dict) -> list[dict]:
    existing = story.get("beats") or []
    beats = []
    for beat in existing:
        narration = (beat.get("narration") or "").strip()
        bullet = (beat.get("bullet") or "").strip()
        if narration and bullet:
            beats.append({"narration": narration, "bullet": bullet})
    if len(beats) >= 3:
        return beats[:3]
    text = story.get("narration") or " ".join(
        f"{beat['narration']} {beat['bullet']}" for beat in beats
    )
    sentences = [item.strip() for item in re.split(r"(?<=[.!?])\s+", text) if item.strip()]
    while len(sentences) < 3:
        sentences.append(sentences[-1] if sentences else story.get("heading", "More details in the source link."))
    chunk_size = max(1, len(sentences) // 3)
    chunks = [" ".join(sentences[i * chunk_size : (i + 1) * chunk_size]) for i in range(3)]
    chunks[-1] = " ".join(sentences[2 * chunk_size :])
    bullets = story.get("bullets") or [story.get("heading", ""), story.get("source", ""), "Why it matters"]
    while len(bullets) < 3:
        bullets.append("Why it matters")
    return [{"narration": chunk or story.get("heading", ""), "bullet": str(bullets[i])[:100]} for i, chunk in enumerate(chunks[:3])]


async def render_audio(text: str, directory: Path, stem: str, rate: str = "+0%") -> tuple[Path, Path]:
    import edge_tts

    audio = directory / f"{stem}.mp3"
    subtitle = directory / f"{stem}.srt"
    text = text.replace("*", "").replace("_", "").replace(" — ", ", ").replace("—", ", ")
    text = re.sub(r"\s+,", ",", text)
    for attempt in range(5):
        try:
            communicate = edge_tts.Communicate(text, VOICE, rate=rate)
            submaker = edge_tts.SubMaker()
            with audio.open("wb") as handle:
                async with asyncio.timeout(45):
                    async for chunk in communicate.stream():
                        if chunk["type"] == "audio":
                            handle.write(chunk["data"])
                        elif chunk["type"] in {"WordBoundary", "SentenceBoundary"}:
                            submaker.feed(chunk)
            subtitle.write_text(submaker.get_srt(), encoding="utf-8")
            actual = duration(audio)
            expected = max(2.0, len(text.split()) / 3.2)
            if actual < expected * 0.55:
                raise RuntimeError(f"truncated audio ({actual:.1f}s for {len(text.split())} words)")
            return audio, subtitle
        except Exception as exc:
            print(f"[tts] {stem} attempt {attempt + 1} failed: {exc}")
            audio.unlink(missing_ok=True)
            await asyncio.sleep(2)
    raise RuntimeError(f"TTS failed for {stem}")


def duration(path: Path) -> float:
    output = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
        text=True,
    )
    return float(output.strip())


def _shift_stamp(stamp: str, seconds: float) -> str:
    hours, minutes, rest = stamp.split(":")
    secs, millis = rest.split(",")
    total = int(hours) * 3600 + int(minutes) * 60 + int(secs) + int(millis) / 1000 + seconds
    whole = int(total)
    ms = int(round((total - whole) * 1000))
    return f"{whole // 3600:02d}:{(whole % 3600) // 60:02d}:{whole % 60:02d},{ms:03d}"


def srt_entries(source: Path, offset: float) -> list[tuple[str, str]]:
    blocks = re.split(r"\n\s*\n", source.read_text(encoding="utf-8").strip())
    entries: list[tuple[str, str]] = []
    for block in blocks:
        lines = [line for line in block.splitlines() if line.strip()]
        if len(lines) < 2:
            continue
        time_index = next((i for i, line in enumerate(lines) if "-->" in line), None)
        if time_index is None:
            continue
        start, _, end = lines[time_index].partition("-->")
        text = " ".join(lines[time_index + 1 :]).strip()
        if not text:
            continue
        entries.append(
            (
                f"{_shift_stamp(start.strip(), offset)} --> {_shift_stamp(end.strip(), offset)}",
                text,
            )
        )
    return entries


def merge_srt(parts: list[tuple[Path, float]], target: Path) -> None:
    entries: list[tuple[str, str]] = []
    for source, offset in parts:
        entries.extend(srt_entries(source, offset))
    lines = []
    for index, (timing, text) in enumerate(entries, 1):
        lines.append(f"{index}\n{timing}\n{text}\n")
    target.write_text("\n".join(lines), encoding="utf-8")


def screenshot_page(url: str, directory: Path, stem: str) -> Path | None:
    png = directory / f"{stem}-page.png"
    profile = directory / f".chrome-shot-{stem}"
    command = [
        str(CHROME), "--headless=new", "--disable-gpu", "--no-sandbox", "--hide-scrollbars",
        f"--user-data-dir={profile}", "--window-size=1280,800", "--virtual-time-budget=2500",
        f"--screenshot={png}", url,
    ]
    try:
        subprocess.run(command, check=True, timeout=25, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        shutil.rmtree(profile, ignore_errors=True)
        return png if png.exists() else None
    except Exception:
        subprocess.run(["pkill", "-f", str(profile)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        shutil.rmtree(profile, ignore_errors=True)
        return None


def fallback_story_card(story: dict, directory: Path, stem: str) -> Path | None:
    colors = {
        "arXiv": ("#b31b1b", "#f3e8e8"),
        "TechCrunch AI": ("#0a7b3e", "#e8f4ec"),
        "OpenAI": ("#111111", "#ececec"),
        "Anthropic": ("#b06a3b", "#f4ece5"),
        "Google DeepMind": ("#1a73e8", "#e8f0fe"),
        "Hugging Face": ("#d4a017", "#fff8e0"),
    }
    fg, bg = colors.get(story.get("source", ""), ("#1f5eff", "#eef3ff"))
    html_path = directory / f"{stem}-card.html"
    png_path = directory / f"{stem}-card.png"
    html_path.write_text(f"""<!doctype html><meta charset="utf-8">
<style>
html,body{{margin:0;width:640px;height:360px;overflow:hidden;background:linear-gradient(135deg,{bg},#ffffff);font-family:"Avenir Next","Helvetica Neue",sans-serif;color:#1c1a16}}
.box{{padding:34px 36px;height:100%;box-sizing:border-box;display:flex;flex-direction:column;justify-content:space-between;border-left:14px solid {fg}}}
.source{{font-size:22px;letter-spacing:.12em;text-transform:uppercase;color:{fg};font-weight:700}}
.headline{{font-size:30px;line-height:1.15;font-weight:700;max-width:520px}}
.tag{{font-size:15px;letter-spacing:.16em;color:#6c665b}}
</style>
<div class="box"><div class="source">{html.escape(story.get('source',''))}</div><div class="headline">{html.escape(story.get('heading',''))}</div><div class="tag">SOURCE CARD · VIDEOAGENT</div></div>""", encoding="utf-8")
    try:
        profile = directory / f".chrome-card-{stem}"
        subprocess.run(
            [str(CHROME), "--headless=new", "--disable-gpu", "--no-sandbox", "--hide-scrollbars",
             f"--user-data-dir={profile}", "--window-size=640,360", "--virtual-time-budget=1500",
             f"--screenshot={png_path}", f"file://{html_path}"],
            check=True, timeout=20, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        shutil.rmtree(profile, ignore_errors=True)
        return png_path if png_path.exists() else None
    except Exception:
        shutil.rmtree(profile, ignore_errors=True)
        return None


def fetch_story_image(story: dict, directory: Path, stem: str) -> Path | None:
    url = story["url"]
    target = directory / f"{stem}-news.jpg"
    source = directory / f"{stem}-news-source"
    try:
        response = httpx.get(url, timeout=20, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"})
        response.raise_for_status()
        soup = BeautifulSoup(response.text, "html.parser")
        candidate = None
        for selector in (
            'meta[property="og:image"]',
            'meta[name="twitter:image"]',
            'meta[property="twitter:image"]',
        ):
            tag = soup.select_one(selector)
            if tag and tag.get("content"):
                candidate = urljoin(url, tag["content"])
                break
        if candidate:
            image = httpx.get(candidate, timeout=25, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"})
            image.raise_for_status()
            source.write_bytes(image.content)
        else:
            shot = screenshot_page(url, directory, stem)
            if shot is None:
                return fallback_story_card(story, directory, stem)
            source = shot
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", str(source),
             "-vf", "scale=640:360:force_original_aspect_ratio=increase,crop=640:360",
             "-q:v", "3", str(target)],
            check=True,
        )
        return target if target.exists() else None
    except Exception as exc:
        print(f"[image] {stem} failed: {exc}")
        shot = screenshot_page(url, directory, stem)
        if shot is None:
            return fallback_story_card(story, directory, stem)
        try:
            subprocess.run(
                ["ffmpeg", "-y", "-loglevel", "error", "-i", str(shot),
                 "-vf", "scale=640:360:force_original_aspect_ratio=increase,crop=640:360",
                 "-q:v", "3", str(target)],
                check=True,
            )
            return target
        except Exception:
            return None


def slide_html(section: dict, *, date_label: str, kind: str, index: int, total: int) -> str:
    heading = html.escape(section.get("heading", ""))
    bullets = [html.escape(str(item)) for item in section.get("bullets", []) if item]
    if kind == "intro":
        heading = "Good morning."
        bullets = []
        section = {**section, "subtitle": f"Today's agenda · {total} stories · 5 minutes"}
    bullets_html = "".join(f"<li>{item}</li>" for item in bullets)
    agenda = section.get("agenda", []) if kind == "intro" else []
    agenda_html = "".join(
        f'<li><span class="idx">{number + 1}</span>{html.escape(str(item))}</li>'
        for number, item in enumerate(agenda)
    )
    agenda_block = f'<ol class="agenda">{agenda_html}</ol>' if agenda else bullets_html
    source = html.escape(section.get("source", ""))
    url = section.get("url", "")
    host = html.escape(urlparse(url).netloc.replace("www.", "")) if url else ""
    short_url = html.escape((urlparse(url).path[:60] + "…") if url and len(url) > 60 else urlparse(url).path)
    number = f"{index + 1}" if kind == "story" else ""
    current = html.escape(section.get("current", ""))
    bullets_html = bullets_html.replace(
        f"<li>{current}</li>",
        f'<li class="current">{current}</li>',
        1,
    )
    image = section.get("image")
    image_html = f'<img class="news" src="file://{image}">' if image else ""
    tag = "AI MORNING BRIEF" if kind != "outro" else "AI MORNING BRIEF"
    return f"""<!doctype html><meta charset="utf-8">
<style>
:root {{ --board:#f7f4e9; --ink:#1c1a16; --blue:#1f5eff; --red:#c8402b; }}
* {{ box-sizing:border-box; }}
html,body {{ margin:0; width:1920px; height:1080px; overflow:hidden; background:var(--board); }}
body {{
  font-family:"Bradley Hand","Chalkboard","Noteworthy","Comic Sans MS",cursive;
  color:var(--ink);
  background-image:
    linear-gradient(rgba(31,94,255,.055) 1px, transparent 1px),
    linear-gradient(90deg, rgba(31,94,255,.055) 1px, transparent 1px),
    radial-gradient(circle at 18% 20%, rgba(255,255,255,.9), transparent 42%);
  background-size:56px 56px, 56px 56px, 100% 100%;
}}
.top {{ position:absolute; left:72px; top:48px; display:flex; gap:18px; align-items:center; font-size:24px; letter-spacing:.16em; color:var(--blue); text-transform:uppercase; }}
.top .dot {{ width:14px; height:14px; border-radius:50%; background:var(--red); }}
.date {{ position:absolute; right:72px; top:48px; font-size:24px; color:#6c665b; }}
.rule {{ position:absolute; left:72px; right:72px; top:96px; height:3px; background:var(--ink); opacity:.22; }}
.content {{ position:absolute; left:86px; top:170px; width:1260px; }}
.number {{ font-family:"Chalkboard","Bradley Hand",cursive; font-size:130px; line-height:.9; color:var(--blue); opacity:.9; }}
h1 {{ margin:8px 0 22px; font-size:68px; line-height:1.02; max-width:1080px; }}
ul {{ margin:0; padding-left:44px; }}
li {{ font-size:30px; line-height:1.38; margin:0 0 12px; max-width:1040px; }}
li.current {{ background:linear-gradient(transparent 68%, #ffe66d 68%); }}
.agenda {{ list-style:none; padding:0; margin:18px 0 0; display:grid; gap:12px; max-width:1420px; }}
.agenda li {{ font-size:31px; line-height:1.2; padding-left:18px; border-left:6px solid var(--blue); }}
.agenda .idx {{ display:inline-block; min-width:34px; color:var(--red); font-family:"Chalkboard",cursive; font-size:26px; }}
li::marker {{ color:var(--red); }}
.source {{ position:absolute; left:88px; bottom:210px; font-size:24px; color:#6c665b; max-width:1150px; }}
.source b {{ color:var(--blue); }}
.news {{ position:absolute; right:80px; top:150px; width:400px; height:250px; object-fit:cover; border:10px solid #fff; box-shadow:0 14px 30px rgba(0,0,0,.22); transform:rotate(2.2deg); background:#fff; }}
.sticky {{ position:absolute; right:88px; top:190px; width:290px; padding:24px 22px; background:#fff3a8; transform:rotate(2.4deg); box-shadow:0 10px 24px rgba(0,0,0,.12); font-size:27px; line-height:1.35; color:#3b3425; }}
.sticky b {{ color:var(--red); }}
.badge {{ position:absolute; right:88px; top:170px; font-size:22px; letter-spacing:.12em; color:var(--blue); text-transform:uppercase; }}
.intro h1 {{ font-size:120px; max-width:1280px; }}
.intro .sub {{ font-size:38px; color:#5b554a; margin-top:22px; }}
.footer {{ position:absolute; left:88px; bottom:170px; font-size:20px; color:#8a8375; letter-spacing:.08em; }}
</style>
<div class="top"><span class="dot"></span> {tag}</div>
<div class="date">{html.escape(date_label)}</div>
<div class="rule"></div>
<div class="content {'intro' if kind == 'intro' else ''}">
  {f'<div class="number">{number}</div>' if number else ''}
  <h1>{heading}</h1>
  {f'<div class="sub">{html.escape(section.get("subtitle", ""))}</div>' if section.get("subtitle") else ''}
  {f'<ol class="agenda">{agenda_html}</ol>' if agenda else f'<ul>{bullets_html}</ul>'}
</div>
{f'<div class="source"><b>{source}</b> · {host}{short_url}</div>' if url else ''}
{image_html}
{f'<div class="sticky"><b>Why it matters</b><br>{html.escape(section.get("sticky", ""))}</div>' if section.get("sticky") else ''}
<div class="footer">VideoAgent · Daily AI Brief · {f"Story {index + 1} / {total}" if kind == "story" else "DAILY BRIEF"}</div>
"""


def render_slide(section: dict, *, date_label: str, kind: str, index: int, total: int, directory: Path, stem: str) -> Path:
    html_path = directory / f"{stem}.html"
    png_path = directory / f"{stem}.png"
    html_path.write_text(slide_html(section, date_label=date_label, kind=kind, index=index, total=total), encoding="utf-8")
    profile = directory / f".chrome-{stem}"
    command = [
        str(CHROME),
        "--headless=new",
        "--disable-gpu",
        "--no-sandbox",
        "--hide-scrollbars",
        "--allow-file-access-from-files",
        f"--user-data-dir={profile}",
        "--window-size=1920,1080",
        "--virtual-time-budget=1800",
        f"--screenshot={png_path}",
        f"file://{html_path}",
    ]
    subprocess.run(command, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    shutil.rmtree(profile, ignore_errors=True)
    return png_path


def build_segment(slide: Path, audio: Path, target: Path) -> None:
    seconds = duration(audio) + 0.5
    subprocess.run(
        [
            "ffmpeg", "-y", "-loglevel", "error",
            "-loop", "1", "-i", str(slide),
            "-i", str(audio),
            "-t", f"{seconds:.3f}",
            "-vf", "scale=1920:1080,format=yuv420p,fade=t=in:st=0:d=0.25",
            "-r", "30",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-c:a", "aac", "-b:a", "128k",
            "-af", "apad=pad_dur=0.5",
            "-shortest",
            str(target),
        ],
        check=True,
    )


def concatenate(segments: list[Path], target: Path) -> None:
    listing = target.parent / "segments.txt"
    listing.write_text("".join(f"file '{segment}'\n" for segment in segments), encoding="utf-8")
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy", str(target)],
        check=True,
    )


def write_ass(source: Path, target: Path) -> None:
    entries: list[tuple[str, str, str]] = []
    blocks = re.split(r"\n\s*\n", source.read_text(encoding="utf-8").strip())
    for block in blocks:
        lines = [line for line in block.splitlines() if line.strip()]
        time_index = next((i for i, line in enumerate(lines) if "-->" in line), None)
        if time_index is None:
            continue
        start, _, end = lines[time_index].partition("-->")
        text = " ".join(lines[time_index + 1 :]).strip()
        if text:
            entries.append((start.strip(), end.strip(), text.replace("\n", " ")))

    def stamp(value: str) -> str:
        hours, minutes, rest = value.split(":")
        secs, ms = rest.split(",")
        return f"{int(hours)}:{minutes}:{secs}.{ms[:2]}"

    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Helvetica,26,&H00FFFFFF,&H000000FF,&H90000000,&H90000000,0,0,0,0,100,100,0,0,3,1.2,0,2,180,180,26,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [header]
    for start, end, text in entries:
        lines.append(f"Dialogue: 0,{stamp(start)},{stamp(end)},Default,,0,0,0,,{text}\n")
    target.write_text("".join(lines), encoding="utf-8")


def burn_subtitles(video: Path, ass: Path, target: Path) -> None:
    subprocess.run(
        [
            "ffmpeg", "-y", "-loglevel", "error", "-i", str(video),
            "-vf", f"ass={ass}",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-c:a", "copy", str(target),
        ],
        check=True,
    )


def upload_youtube(video: Path, title: str, description: str, privacy: str) -> str | None:
    if not os.environ.get("DAILY_NEWS_UPLOAD", "0") == "1":
        return None
    client = Path(os.environ.get("YOUTUBE_CLIENT_SECRETS", "~/.config/videoagent/youtube-client.json")).expanduser()
    token = Path(os.environ.get("YOUTUBE_TOKEN", "~/.config/videoagent/youtube-token.json")).expanduser()
    if not client.exists() or not token.exists():
        print("[youtube] client/token missing; leaving the episode local")
        return None
    command = [
        "uv", "run", "--with", "google-api-python-client", "--with", "google-auth-oauthlib",
        "python", str(ROOT / "scripts" / "upload-youtube.py"),
        "--file", str(video), "--title", title[:100], "--description", description[:5000],
        "--privacy", privacy,
    ]
    result = subprocess.run(command, cwd=ROOT, text=True, capture_output=True)
    print(result.stdout[-1000:])
    if result.returncode != 0:
        print(result.stderr[-1000:])
        return None
    match = re.search(r"https://youtu\.be/\S+", result.stdout)
    return match.group(0) if match else None


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--date", default=datetime.now().strftime("%Y-%m-%d"))
    parser.add_argument("--stories", type=int, default=5)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--skip-video", action="store_true")
    parser.add_argument("--no-upload", action="store_true")
    parser.add_argument("--privacy", default="unlisted", choices=["private", "unlisted", "public"])
    parser.add_argument("--target-seconds", type=int, default=300)
    args = parser.parse_args()
    os.environ.setdefault("DAILY_NEWS_UPLOAD", "0")

    out = (args.out or (OUTPUT_ROOT / args.date)).expanduser()
    work = out / "work"
    work.mkdir(parents=True, exist_ok=True)
    date_label = datetime.strptime(args.date, "%Y-%m-%d").strftime("%B %d, %Y")

    print(f"[1/6] fetching sources -> {out}")
    items = collect_items()
    (out / "candidates.json").write_text(json.dumps(items, indent=2), encoding="utf-8")
    print(f"[fetch] {len(items)} candidates")
    if len(items) < args.stories:
        raise SystemExit("Not enough news items to build an episode.")

    print("[2/6] editor pass")
    data = call_llm(items, date_label, args.stories)
    (out / "script.json").write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    sources = [
        {"title": story["heading"], "source": story["source"], "url": story["url"]}
        for story in data["stories"]
    ]
    (out / "sources.json").write_text(json.dumps(sources, indent=2, ensure_ascii=False), encoding="utf-8")

    print("[3/6] artwork")
    for index, story in enumerate(data["stories"]):
        story["image"] = fetch_story_image(story, work, f"story-{index + 1}")
        print(f"  story-{index + 1}: {'image' if story['image'] else 'no image'}")

    print("[4/6] narration")
    intro = {**data["intro"], "agenda": [story["heading"] for story in data["stories"]]}
    sections: list[tuple[str, dict]] = [("intro", intro)]
    for story_index, story in enumerate(data["stories"]):
        visible: list[str] = []
        for beat_index, beat in enumerate(story["beats"]):
            visible.append(beat["bullet"])
            sections.append(
                (
                    f"story-{story_index + 1}-{beat_index + 1}",
                    {
                        **story,
                        "narration": beat["narration"],
                        "bullets": visible.copy(),
                        "current": beat["bullet"],
                        "story_index": story_index,
                    },
                )
            )
    sections.append(("outro", data["outro"]))
    if args.skip_video:
        print("skip-video set; stopping after script")
        return
    audio_paths: list[tuple[str, dict, Path, Path]] = []
    for stem, section in sections:
        text = section.get("narration", "").strip()
        if not text:
            continue
        audio, subtitle = asyncio.run(render_audio(text, work, stem))
        audio_paths.append((stem, section, audio, subtitle))
        print(f"  {stem}: {duration(audio):.1f}s")
    total_seconds = sum(duration(audio) for _, _, audio, _ in audio_paths)
    print(f"[tts] total {total_seconds:.1f}s")

    if args.target_seconds > 0 and total_seconds > args.target_seconds * 1.06:
        rate_percent = max(0, min(30, round((total_seconds / args.target_seconds - 1) * 100)))
        rate = f"{rate_percent:+d}%"
        print(f"[tts] speeding up to {rate} for a {args.target_seconds}s target")
        audio_paths = []
        for stem, section in sections:
            text = section.get("narration", "").strip()
            if not text:
                continue
            audio, subtitle = asyncio.run(render_audio(text, work, stem, rate))
            audio_paths.append((stem, section, audio, subtitle))
        total_seconds = sum(duration(audio) for _, _, audio, _ in audio_paths)
        print(f"[tts] retimed total {total_seconds:.1f}s")

    print("[4/6] whiteboard slides")
    slides: list[tuple[str, dict, Path, Path, Path]] = []
    for _index, (stem, section, audio, subtitle) in enumerate(audio_paths):
        kind = "intro" if stem == "intro" else "outro" if stem == "outro" else "story"
        story_index = section.get("story_index", 0)
        slide = render_slide(section, date_label=date_label, kind=kind, index=story_index, total=args.stories, directory=work, stem=stem)
        slides.append((stem, section, audio, subtitle, slide))

    print("[5/6] segments")
    segments: list[Path] = []
    srt_parts: list[tuple[Path, float]] = []
    offset = 0.0
    for stem, _section, audio, subtitle, slide in slides:
        segment = work / f"{stem}.mp4"
        build_segment(slide, audio, segment)
        segments.append(segment)
        if subtitle.exists():
            srt_parts.append((subtitle, offset))
        offset += duration(segment)
    merged = out / "episode-raw.mp4"
    concatenate(segments, merged)
    full_srt = out / "captions.srt"
    merge_srt(srt_parts, full_srt)
    captions = work / "captions.ass"
    write_ass(full_srt, captions)
    final = out / f"AI-Morning-Brief-{args.date}.mp4"
    try:
        burn_subtitles(merged, captions, final)
    except Exception as exc:
        print(f"[subs] burn failed, keeping raw video: {exc}")
        shutil.copyfile(merged, final)
    print(f"[video] {final} ({duration(final):.1f}s)")

    description_lines = [
        f"{data['episode_title']}",
        "",
        "Your daily 5-minute AI briefing, explained like a morning whiteboard stand-up.",
        "",
        "Stories:",
    ]
    for index, source in enumerate(sources, 1):
        description_lines.append(f"{index}. {source['title']} ({source['source']}) - {source['url']}")
    description_lines += ["", "Generated by VideoAgent.", "", "#AI #MachineLearning #TechNews"]
    description = "\n".join(description_lines)
    (out / "description.txt").write_text(description, encoding="utf-8")
    (out / "manifest.json").write_text(
        json.dumps({"date": args.date, "video": str(final), "duration": duration(final), "sources": sources}, indent=2),
        encoding="utf-8",
    )

    print("[6/6] youtube")
    url = upload_youtube(final, data["episode_title"], description, args.privacy)
    if url:
        (out / "youtube-url.txt").write_text(url + "\n", encoding="utf-8")
        print(f"[youtube] {url}")
    else:
        print("[youtube] skipped or failed; local episode is ready")


if __name__ == "__main__":
    main()
