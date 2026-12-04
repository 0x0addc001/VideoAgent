"""Built-in music tracks available to every project."""

from __future__ import annotations

import asyncio
import hashlib
import shutil
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from videoagent.config import Settings
from videoagent.errors import AppError
from videoagent.models import Asset


@dataclass(frozen=True)
class MusicTrack:
    id: str
    title: str
    filename: str


MUSIC_TRACKS: tuple[MusicTrack, ...] = (
    MusicTrack(
        id="beautiful-dream",
        title="Beautiful Dream",
        filename="mixkit-beautiful-dream-493.mp3",
    ),
    MusicTrack(
        id="long-road",
        title="The Long Road",
        filename="mixkit-the-long-road-52.mp3",
    ),
)


def music_source_dir() -> Path:
    return (
        Path(__file__).resolve().parents[5]
        / "apps"
        / "web"
        / "public"
        / "media"
        / "music"
    )


def list_music_tracks() -> list[MusicTrack]:
    return list(MUSIC_TRACKS)


async def add_music_to_project(
    session: AsyncSession,
    *,
    project_id: UUID,
    user_id: UUID,
    track_id: str,
    settings: Settings,
) -> Asset:
    track = next((item for item in MUSIC_TRACKS if item.id == track_id), None)
    if track is None:
        raise AppError(
            status_code=404,
            code="MUSIC_TRACK_NOT_FOUND",
            message="The music track was not found.",
        )
    source = music_source_dir() / track.filename
    if not source.is_file():
        raise AppError(
            status_code=404,
            code="MUSIC_TRACK_NOT_FOUND",
            message="The music file is missing.",
        )
    content = await asyncio.to_thread(source.read_bytes)
    checksum = hashlib.sha256(content).hexdigest()
    existing = await session.scalar(
        select(Asset).where(
            Asset.project_id == project_id,
            Asset.kind == "music",
            Asset.checksum == checksum,
            Asset.deleted_at.is_(None),
        )
    )
    if existing is not None:
        return existing

    media_dir = Path(settings.media_dir).expanduser().resolve()  # noqa: ASYNC240
    media_dir.mkdir(parents=True, exist_ok=True)
    storage_key = f"{uuid4().hex}.mp3"
    target = media_dir / storage_key
    await asyncio.to_thread(shutil.copyfile, source, target)
    asset = Asset(
        owner_id=user_id,
        project_id=project_id,
        kind="music",
        filename=f"{track.title}.mp3",
        content_type="audio/mpeg",
        storage_key=storage_key,
        byte_size=len(content),
        checksum=checksum,
    )
    session.add(asset)
    await session.commit()
    await session.refresh(asset)
    return asset
