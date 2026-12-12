"""Timeline compiler/renderer with per-clip video caching."""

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
from videoagent.services.music_library import MUSIC_TRACKS, music_source_dir
from videoagent.services.timeline_compile import compile_timeline_manifest
from videoagent.services.timeline_ir import (
    AssetSource,
    GeneratedSource,
    MusicSource,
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
) -> tuple[Asset, Path]:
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
    return asset, path


def _is_image(asset: Asset) -> bool:
    return asset.content_type.startswith("image/")


def _is_audio(asset: Asset) -> bool:
    return asset.content_type.startswith("audio/")


def _text_filter(
    *,
    text_file: Path,
    clip_start: float,
    clip_duration: float,
    transform: object,
) -> str:
    x_value = getattr(transform, "x", 0)
    y_value = getattr(transform, "y", 0)
    height = getattr(transform, "height", None)
    opacity = getattr(transform, "opacity", 1)
    fontsize = max(12, int(height)) if height else 48
    x = str(int(x_value)) if x_value > 0 else "(w-text_w)/2"
    y = str(int(y_value)) if y_value > 0 else "h-text_h-80"
    return (
        f"drawtext=textfile={text_file}:fontcolor=white@{opacity:.3f}:"
        f"fontsize={fontsize}:x={x}:y={y}:"
        f"enable='between(t,{clip_start:.3f},{clip_start + clip_duration:.3f})'"
    )


def _image_scale(transform: object) -> str:
    width = getattr(transform, "width", None)
    height = getattr(transform, "height", None)
    if width and height:
        return f"scale={int(width)}:{int(height)}"
    if width:
        return f"scale={int(width)}:-1"
    if height:
        return f"scale=-1:{int(height)}"
    return "null"


async def _normalized_video(
    *,
    source_path: Path,
    cache_dir: Path,
    cache_key: str,
    source_start: float,
    duration: float,
    width: int,
    height: int,
    fps: float,
    ffmpeg: str,
) -> Path:
    """Return a normalized clip from the clip cache, creating it if needed."""
    target = cache_dir / f"{cache_key}.mp4"
    if target.is_file() and target.stat().st_size > 0:
        return target
    cache_dir.mkdir(parents=True, exist_ok=True)  # noqa: ASYNC240
    temporary = cache_dir / f".{cache_key}-{uuid4().hex}.tmp.mp4"
    try:
        await _run(
            [
                ffmpeg,
                "-y",
                "-i",
                str(source_path),
                "-vf",
                f"trim=start={source_start:.3f}:duration={duration:.3f},"
                f"setpts=PTS-STARTPTS,"
                f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
                f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps}",
                "-t",
                f"{duration:.3f}",
                "-an",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                str(temporary),
            ]
        )
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    return target


async def render_project_timeline(
    session: AsyncSession,
    *,
    project: Project,
    timeline: ProjectTimeline,
    settings: Settings,
    requested_by: UUID,
    force: bool = False,
) -> TimelineRenderRead:
    spec = TimelineSpec.model_validate(timeline.spec)
    video_track = next((track for track in spec.tracks if track.type == "video"), None)
    if video_track is None or not video_track.clips:
        raise AppError(
            status_code=422,
            code="TIMELINE_EMPTY",
            message="The timeline has no video clips.",
        )

    total_duration = max(
        (clip.start + clip.duration for track in spec.tracks for clip in track.clips),
        default=0,
    )
    if total_duration <= 0:
        raise AppError(
            status_code=422,
            code="TIMELINE_EMPTY",
            message="The timeline has no duration.",
        )

    cache_filename = f"{project.title}-timeline-{timeline.checksum[:12]}.mp4"
    cached = await session.scalar(
        select(Asset)
        .where(
            Asset.project_id == project.id,
            Asset.kind == "export",
            Asset.filename == cache_filename,
            Asset.deleted_at.is_(None),
        )
        .order_by(Asset.created_at.desc())
    )
    if cached is not None and not force:
        read = asset_read(cached)
        return TimelineRenderRead(
            asset_id=cached.id,
            content_url=read.content_url,
            filename=cached.filename,
        )

    manifest = await compile_timeline_manifest(
        session,
        project_id=project.id,
        timeline=timeline,
    )
    clip_keys = {
        node.clip_id: node.cache_key
        for node in manifest.nodes
        if node.clip_id is not None
    }

    output_dir = Path(settings.media_dir).expanduser().resolve()  # noqa: ASYNC240
    output_dir.mkdir(parents=True, exist_ok=True)
    cache_dir = output_dir / "timeline-cache"
    with tempfile.TemporaryDirectory(prefix="videoagent-timeline-") as temporary:
        work = Path(temporary)
        command: list[str] = [
            settings.ffmpeg_command,
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"color=c=0x111111:s={spec.canvas.width}x{spec.canvas.height}:r={spec.canvas.fps}:d={total_duration:.3f}",
        ]
        filters: list[str] = []
        inputs: list[int] = []
        current = "base0"
        filters.append(f"[0:v]null[{current}]")

        cursor = 0.0
        for index, clip in enumerate(sorted(video_track.clips, key=lambda item: item.start)):
            if clip.start < cursor - 0.01:
                raise AppError(
                    status_code=422,
                    code="TIMELINE_OVERLAP",
                    message="Video clips overlap on the main track.",
                )
            cursor = clip.start + clip.duration
            if isinstance(clip.source, TextSource):
                text_file = work / f"text-{index}.txt"
                text_file.write_text(clip.source.text, encoding="utf-8")
                label = f"base{index + 1}"
                text_filter = _text_filter(
                    text_file=text_file,
                    clip_start=clip.start,
                    clip_duration=clip.duration,
                    transform=clip.transform,
                )
                filters.append(f"[{current}]{text_filter}[{label}]")
                current = label
                continue
            if not isinstance(clip.source, (GeneratedSource, AssetSource)):
                continue
            asset, video_path = await _resolve_source(
                session,
                project_id=project.id,
                source=clip.source,
                settings=settings,
            )
            if _is_audio(asset) or _is_image(asset):
                continue
            source_start = getattr(clip.source, "in_seconds", 0)
            normalized = await _normalized_video(
                source_path=video_path,
                cache_dir=cache_dir,
                cache_key=clip_keys[clip.id],
                source_start=source_start,
                duration=clip.duration,
                width=spec.canvas.width,
                height=spec.canvas.height,
                fps=spec.canvas.fps,
                ffmpeg=settings.ffmpeg_command,
            )
            input_index = len(inputs) + 1
            inputs.append(input_index)
            command.extend(["-i", str(normalized)])
            label = f"video{index}"
            filters.append(
                f"[{input_index}:v]setpts=PTS-STARTPTS+{clip.start:.3f}/TB[{label}]"
            )
            out = f"base{index + 1}"
            clip_end = clip.start + clip.duration
            filters.append(
                f"[{current}][{label}]overlay=0:0:"
                f"enable='between(t,{clip.start:.3f},{clip_end:.3f})'[{out}]"
            )
            current = out

        # Image/logo overlays and text overlays.
        for track in spec.tracks:
            if track.type != "overlay":
                continue
            for index, clip in enumerate(sorted(track.clips, key=lambda item: item.start)):
                if isinstance(clip.source, TextSource):
                    text_file = work / f"overlay-text-{index}.txt"
                    text_file.write_text(clip.source.text, encoding="utf-8")
                    label = f"overlay{index}"
                    text_filter = _text_filter(
                        text_file=text_file,
                        clip_start=clip.start,
                        clip_duration=clip.duration,
                        transform=clip.transform,
                    )
                    filters.append(f"[{current}]{text_filter}[{label}]")
                    current = label
                elif isinstance(clip.source, AssetSource):
                    asset, image_path = await _resolve_source(
                        session,
                        project_id=project.id,
                        source=clip.source,
                        settings=settings,
                    )
                    if not _is_image(asset):
                        continue
                    input_index = len(inputs) + 1
                    inputs.append(input_index)
                    command.extend(["-loop", "1", "-i", str(image_path)])
                    label = f"image{index}"
                    filters.append(
                        f"[{input_index}:v]trim=duration={clip.duration:.3f},"
                        f"setpts=PTS-STARTPTS+{clip.start:.3f}/TB,{_image_scale(clip.transform)},"
                        f"format=rgba,colorchannelmixer=aa={clip.transform.opacity:.3f}[{label}]"
                    )
                    out = f"overlay{index}"
                    clip_end = clip.start + clip.duration
                    filters.append(
                        f"[{current}][{label}]overlay={int(clip.transform.x)}:"
                        f"{int(clip.transform.y)}:"
                        f"enable='between(t,{clip.start:.3f},{clip_end:.3f})'[{out}]"
                    )
                    current = out

        # Audio: uploaded voice/video audio and built-in music are mixed on the
        # final timeline. Music loops to cover its requested duration.
        audio_labels: list[str] = []
        audio_index = 0
        for track in spec.tracks:
            if track.type != "audio":
                continue
            for clip in sorted(track.clips, key=lambda item: item.start):
                audio_path: Path | None = None
                loop_music = False
                if isinstance(clip.source, AssetSource):
                    asset, audio_path = await _resolve_source(
                        session,
                        project_id=project.id,
                        source=clip.source,
                        settings=settings,
                    )
                    if not (_is_audio(asset) or asset.content_type.startswith("video/")):
                        continue
                elif isinstance(clip.source, MusicSource):
                    track_info = next(
                        (item for item in MUSIC_TRACKS if item.id == clip.source.track_id),
                        None,
                    )
                    if track_info is None:
                        raise AppError(
                            status_code=422,
                            code="TIMELINE_MUSIC_MISSING",
                            message=f"Unknown music track: {clip.source.track_id}",
                        )
                    audio_path = music_source_dir() / track_info.filename
                    if not audio_path.is_file():
                        raise AppError(
                            status_code=422,
                            code="TIMELINE_MUSIC_MISSING",
                            message="A timeline music file is unavailable.",
                        )
                    loop_music = True
                else:
                    continue

                input_index = len(inputs) + 1
                inputs.append(input_index)
                if loop_music:
                    command.extend(["-stream_loop", "-1", "-i", str(audio_path)])
                else:
                    command.extend(["-i", str(audio_path)])
                label = f"audio{audio_index}"
                delay = max(0, int(clip.start * 1000))
                source_start = getattr(clip.source, "in_seconds", 0)
                filters.append(
                    f"[{input_index}:a]atrim=start={source_start:.3f}:"
                    f"duration={clip.duration:.3f},"
                    f"asetpts=PTS-STARTPTS,volume={clip.gain_db:.2f}dB,"
                    f"adelay={delay}|{delay}[{label}]"
                )
                audio_labels.append(label)
                audio_index += 1

        audio_map: str | None = None
        if audio_labels:
            if len(audio_labels) == 1:
                audio_map = audio_labels[0]
            else:
                audio_map = "mixed_audio"
                filters.append(
                    f"{''.join(f'[{label}]' for label in audio_labels)}"
                    f"amix=inputs={len(audio_labels)}:duration=longest:normalize=0[{audio_map}]"
                )

        filters.append(f"[{current}]format=yuv420p[vout]")
        command.extend(
            [
                "-filter_complex",
                ";".join(filters),
                "-map",
                "[vout]",
            ]
        )
        if audio_map:
            command.extend(["-map", f"[{audio_map}]", "-c:a", "aac", "-b:a", "192k"])
        else:
            command.extend(["-an"])
        command.extend(
            [
                "-t",
                f"{total_duration:.3f}",
                "-r",
                str(spec.canvas.fps),
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                str(work / "timeline.mp4"),
            ]
        )
        await _run(command)

        final = work / "timeline.mp4"
        storage_key = f"timeline-{uuid4().hex}.mp4"
        target = output_dir / storage_key
        shutil.copyfile(final, target)

    content = await asyncio.to_thread(target.read_bytes)
    asset = Asset(
        owner_id=requested_by,
        project_id=project.id,
        kind="export",
        filename=cache_filename,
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
