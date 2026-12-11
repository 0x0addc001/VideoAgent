"""Minimal TimelineSpec renderer.

This is deliberately a first vertical slice: video clips are normalized and
concatenated, text clips become title cards, and overlay text is burned in.
Audio mixing and provider-control-video lowering are follow-up passes.
"""

from __future__ import annotations

import asyncio
import hashlib
import shutil
import tempfile
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from videoagent.config import Settings
from videoagent.errors import AppError
from videoagent.models import Asset, Project, ProjectTimeline, Shot, Storyboard
from videoagent.schemas import TimelineRenderRead
from videoagent.services.media import asset_file, asset_read
from videoagent.services.timeline_ir import (
    AssetSource,
    GeneratedSource,
    TextSource,
    TimelineSpec,
)


async def _run(command: list[str]) -> None:
    process = await asyncio.create_subprocess_exec(
        *command,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _, stderr = await process.communicate()
    if process.returncode != 0:
        raise AppError(
            status_code=422,
            code="TIMELINE_RENDER_FAILED",
            message=stderr.decode("utf-8", errors="replace")[-1600:],
        )


async def _resolve_source(
    session: AsyncSession,
    *,
    project_id: UUID,
    source: GeneratedSource | AssetSource,
    settings: Settings,
) -> Path:
    if isinstance(source, GeneratedSource):
        asset = await session.scalar(
            select(Asset)
            .join(Shot, Shot.id == Asset.shot_id)
            .join(Storyboard, Storyboard.id == Shot.storyboard_id)
            .where(
                Storyboard.project_id == project_id,
                Shot.id == source.shot_id,
                Asset.kind == "generated",
                Asset.deleted_at.is_(None),
            )
            .order_by(Asset.created_at.desc())
        )
    else:
        asset = await session.scalar(
            select(Asset).where(
                Asset.id == source.asset_id,
                Asset.project_id == project_id,
                Asset.deleted_at.is_(None),
            )
        )
    if asset is None:
        raise AppError(
            status_code=422,
            code="TIMELINE_MEDIA_MISSING",
            message="A timeline clip has no rendered source asset.",
        )
    path = await asset_file(asset, settings)
    if not path.is_file():
        raise AppError(
            status_code=422,
            code="TIMELINE_MEDIA_MISSING",
            message="A timeline source file is unavailable.",
        )
    return path


async def render_project_timeline(
    session: AsyncSession,
    *,
    project: Project,
    timeline: ProjectTimeline,
    settings: Settings,
    requested_by: UUID,
) -> TimelineRenderRead:
    spec = TimelineSpec.model_validate(timeline.spec)
    video_track = next((track for track in spec.tracks if track.type == "video"), None)
    if video_track is None or not video_track.clips:
        raise AppError(
            status_code=422,
            code="TIMELINE_EMPTY",
            message="The timeline has no video clips.",
        )

    output_dir = Path(settings.media_dir).expanduser().resolve()  # noqa: ASYNC240
    output_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="videoagent-timeline-") as temporary:
        work = Path(temporary)
        segments: list[Path] = []
        cursor = 0.0
        for index, clip in enumerate(sorted(video_track.clips, key=lambda item: item.start)):
            if clip.start < cursor - 0.01:
                raise AppError(
                    status_code=422,
                    code="TIMELINE_OVERLAP",
                    message="Video clips overlap on the main track.",
                )
            if clip.start > cursor + 0.01:
                filler = work / f"filler-{index}.mp4"
                await _run(
                    [
                        settings.ffmpeg_command,
                        "-y",
                        "-f",
                        "lavfi",
                        "-i",
                        f"color=c=0x111111:s={spec.canvas.width}x{spec.canvas.height}:r={spec.canvas.fps}",
                        "-t",
                        f"{clip.start - cursor:.3f}",
                        "-c:v",
                        "libx264",
                        "-pix_fmt",
                        "yuv420p",
                        str(filler),
                    ]
                )
                segments.append(filler)
            segment = work / f"clip-{index}.mp4"
            if isinstance(clip.source, TextSource):
                text_file = work / f"clip-{index}.txt"
                text_file.write_text(clip.source.text, encoding="utf-8")
                await _run(
                    [
                        settings.ffmpeg_command,
                        "-y",
                        "-f",
                        "lavfi",
                        "-i",
                        f"color=c=0x111111:s={spec.canvas.width}x{spec.canvas.height}:r={spec.canvas.fps}",
                        "-vf",
                        "drawtext=textfile="
                        f"{text_file}:fontcolor=white:fontsize=64:x=(w-text_w)/2:y=(h-text_h)/2",
                        "-t",
                        f"{clip.duration:.3f}",
                        "-c:v",
                        "libx264",
                        "-pix_fmt",
                        "yuv420p",
                        str(segment),
                    ]
                )
            elif isinstance(clip.source, (GeneratedSource, AssetSource)):
                source_path = await _resolve_source(
                    session,
                    project_id=project.id,
                    source=clip.source,
                    settings=settings,
                )
                await _run(
                    [
                        settings.ffmpeg_command,
                        "-y",
                        "-i",
                        str(source_path),
                        "-t",
                        f"{clip.duration:.3f}",
                        "-vf",
                        f"scale={spec.canvas.width}:{spec.canvas.height}:force_original_aspect_ratio=decrease,"
                        f"pad={spec.canvas.width}:{spec.canvas.height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={spec.canvas.fps}",
                        "-an",
                        "-c:v",
                        "libx264",
                        "-pix_fmt",
                        "yuv420p",
                        str(segment),
                    ]
                )
            else:
                continue
            segments.append(segment)
            cursor = clip.start + clip.duration

        concat_file = work / "concat.txt"
        concat_file.write_text(
            "".join(f"file '{segment}'\n" for segment in segments),
            encoding="utf-8",
        )
        merged = work / "merged.mp4"
        await _run(
            [
                settings.ffmpeg_command,
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_file),
                "-c",
                "copy",
                str(merged),
            ]
        )

        # Burn overlay text clips.  This is a deliberately small first pass.
        overlays = [
            (clip.source, clip)
            for track in spec.tracks
            if track.type == "overlay"
            for clip in track.clips
            if isinstance(clip.source, TextSource)
        ]
        final = work / "timeline.mp4"
        if overlays:
            filters = []
            for index, (source, clip) in enumerate(overlays):
                text_file = work / f"overlay-{index}.txt"
                text_file.write_text(source.text, encoding="utf-8")
                filters.append(
                    "drawtext=textfile="
                    f"{text_file}:fontcolor=white:fontsize=48:x=(w-text_w)/2:y=h-text_h-80:"
                    f"enable='between(t,{clip.start:.3f},{clip.start + clip.duration:.3f})'"
                )
            await _run(
                [
                    settings.ffmpeg_command,
                    "-y",
                    "-i",
                    str(merged),
                    "-vf",
                    ",".join(filters),
                    "-c:v",
                    "libx264",
                    "-pix_fmt",
                    "yuv420p",
                    "-an",
                    str(final),
                ]
            )
        else:
            shutil.copyfile(merged, final)

        storage_key = f"timeline-{uuid4().hex}.mp4"
        target = output_dir / storage_key
        shutil.copyfile(final, target)

    content = await asyncio.to_thread(target.read_bytes)
    asset = Asset(
        owner_id=requested_by,
        project_id=project.id,
        kind="export",
        filename=f"{project.title}-timeline.mp4",
        content_type="video/mp4",
        storage_key=storage_key,
        byte_size=len(content),
        checksum=hashlib.sha256(content).hexdigest(),
        permission="private",
    )
    session.add(asset)
    await session.commit()
    await session.refresh(asset)
    read = asset_read(asset)
    return TimelineRenderRead(
        asset_id=asset.id,
        content_url=read.content_url,
        filename=asset.filename,
    )
