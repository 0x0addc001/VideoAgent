"""Deterministic pre-VLM review for rendered timelines."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any, Literal, cast

from pydantic import BaseModel, Field

from videoagent.config import Settings
from videoagent.errors import AppError


class ReviewCheck(BaseModel):
    name: str
    status: Literal["pass", "warn", "fail"]
    detail: str


class TimelineReview(BaseModel):
    checks: list[ReviewCheck] = Field(default_factory=list)
    duration_seconds: float | None = None
    width: int | None = None
    height: int | None = None
    has_audio: bool = False


async def _probe(path: Path, settings: Settings) -> dict[str, Any]:
    process = await asyncio.create_subprocess_exec(
        settings.ffprobe_command,
        "-v",
        "error",
        "-show_entries",
        "format=duration:stream=codec_type,width,height,avg_frame_rate",
        "-of",
        "json",
        str(path),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await process.communicate()
    if process.returncode != 0:
        raise AppError(
            status_code=422,
            code="TIMELINE_REVIEW_FAILED",
            message=stderr.decode("utf-8", errors="replace")[-1200:],
        )
    return cast(dict[str, Any], json.loads(stdout.decode("utf-8")))


async def _detect(path: Path, settings: Settings) -> tuple[list[str], list[str]]:
    process = await asyncio.create_subprocess_exec(
        settings.ffmpeg_command,
        "-hide_banner",
        "-i",
        str(path),
        "-vf",
        "blackdetect=d=0.2:pix_th=0.10,freezedetect=n=0.001:d=1.0",
        "-an",
        "-f",
        "null",
        "-",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _, stderr = await process.communicate()
    text = stderr.decode("utf-8", errors="replace")
    black = re.findall(r"black_start:([0-9.]+) black_end:([0-9.]+)", text)
    frozen = re.findall(r"freeze_start: ([0-9.]+)", text)
    return [f"{start}-{end}s" for start, end in black], frozen


async def review_timeline_asset(
    path: Path,
    *,
    settings: Settings,
    expected_duration: float,
    expected_width: int,
    expected_height: int,
    expected_audio: bool,
) -> TimelineReview:
    probe = await _probe(path, settings)
    streams = probe.get("streams", [])
    video = next((item for item in streams if item.get("codec_type") == "video"), None)
    audio = next((item for item in streams if item.get("codec_type") == "audio"), None)
    duration_raw = probe.get("format", {}).get("duration")
    duration = float(duration_raw) if duration_raw is not None else None
    width = int(video["width"]) if video and "width" in video else None
    height = int(video["height"]) if video and "height" in video else None
    checks: list[ReviewCheck] = []

    if duration is None:
        checks.append(ReviewCheck(name="duration", status="fail", detail="missing duration"))
    else:
        tolerance = max(0.25, expected_duration * 0.02)
        delta = abs(duration - expected_duration)
        checks.append(
            ReviewCheck(
                name="duration",
                status="pass" if delta <= tolerance else "fail",
                detail=(
                    f"actual={duration:.3f}s expected={expected_duration:.3f}s "
                    f"tolerance={tolerance:.3f}s"
                ),
            )
        )

    if width is None or height is None:
        checks.append(ReviewCheck(name="resolution", status="fail", detail="missing video stream"))
    else:
        checks.append(
            ReviewCheck(
                name="resolution",
                status="pass"
                if (width, height) == (expected_width, expected_height)
                else "fail",
                detail=f"actual={width}x{height} expected={expected_width}x{expected_height}",
            )
        )

    checks.append(
        ReviewCheck(
            name="audio",
            status="pass" if bool(audio) == expected_audio else "fail",
            detail=(
                f"actual={'present' if audio else 'absent'} "
                f"expected={'present' if expected_audio else 'absent'}"
            ),
        )
    )

    black, frozen = await _detect(path, settings)
    checks.append(
        ReviewCheck(
            name="black_segments",
            status="warn" if black else "pass",
            detail=", ".join(black) if black else "none",
        )
    )
    checks.append(
        ReviewCheck(
            name="frozen_segments",
            status="warn" if frozen else "pass",
            detail=", ".join(frozen) if frozen else "none",
        )
    )
    return TimelineReview(
        checks=checks,
        duration_seconds=duration,
        width=width,
        height=height,
        has_audio=bool(audio),
    )
