"""Low-resolution preview proxy for rendered timelines."""

from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from videoagent.config import Settings
from videoagent.errors import AppError
from videoagent.models import Asset, Project
from videoagent.schemas import TimelineRenderRead
from videoagent.services.media import asset_file, asset_read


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
            code="TIMELINE_PREVIEW_FAILED",
            message=stderr.decode("utf-8", errors="replace")[-1200:],
        )


async def create_timeline_preview(
    session: AsyncSession,
    *,
    project: Project,
    source: Asset,
    settings: Settings,
    requested_by: UUID,
) -> TimelineRenderRead:
    filename = f"{project.title}-timeline-{source.checksum[:12]}-preview.mp4"
    existing = await session.scalar(
        select(Asset)
        .where(
            Asset.project_id == project.id,
            Asset.kind == "export",
            Asset.filename == filename,
            Asset.deleted_at.is_(None),
        )
        .order_by(Asset.created_at.desc())
    )
    if existing is not None:
        read = asset_read(existing)
        return TimelineRenderRead(
            asset_id=existing.id,
            content_url=read.content_url,
            filename=existing.filename,
        )

    source_path = await asset_file(source, settings)
    media_dir = Path(settings.media_dir).expanduser().resolve()  # noqa: ASYNC240
    media_dir.mkdir(parents=True, exist_ok=True)
    storage_key = f"timeline-preview-{source.checksum[:12]}.mp4"
    target = media_dir / storage_key
    await _run(
        [
            settings.ffmpeg_command,
            "-y",
            "-i",
            str(source_path),
            "-vf",
            "scale='min(640,iw)':-2",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "30",
            "-c:a",
            "aac",
            "-b:a",
            "96k",
            "-movflags",
            "+faststart",
            str(target),
        ]
    )
    content = await asyncio.to_thread(target.read_bytes)
    asset = Asset(
        owner_id=requested_by,
        project_id=project.id,
        kind="export",
        filename=filename,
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
