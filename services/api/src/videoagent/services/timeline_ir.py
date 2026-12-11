"""Versioned intermediate representation for timeline compilation.

This module is intentionally independent of the database and providers.  The
API layer will persist a ``TimelineSpec`` as a validated JSON document; the
compiler and renderer consume the typed model.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator


class Canvas(BaseModel):
    width: int = Field(default=1920, ge=16, le=16384)
    height: int = Field(default=1080, ge=16, le=16384)
    fps: float = Field(default=30, gt=0, le=240)


class GeneratedSource(BaseModel):
    type: Literal["generated"] = "generated"
    shot_id: UUID


class AssetSource(BaseModel):
    type: Literal["asset"] = "asset"
    asset_id: UUID
    in_seconds: float = Field(default=0, ge=0)
    out_seconds: float | None = Field(default=None, gt=0)


class TextSource(BaseModel):
    type: Literal["text"] = "text"
    text: str = Field(min_length=1, max_length=4000)
    style: str = Field(default="title", max_length=40)


class MusicSource(BaseModel):
    type: Literal["music"] = "music"
    track_id: str = Field(min_length=1, max_length=120)


class CompositionSource(BaseModel):
    type: Literal["composition"] = "composition"
    timeline_id: UUID


ClipSource = Annotated[
    GeneratedSource | AssetSource | TextSource | MusicSource | CompositionSource,
    Field(discriminator="type"),
]


class Transform(BaseModel):
    x: float = 0
    y: float = 0
    width: float | None = Field(default=None, gt=0)
    height: float | None = Field(default=None, gt=0)
    rotation: float = 0
    opacity: float = Field(default=1, ge=0, le=1)


class Clip(BaseModel):
    id: str = Field(min_length=1, max_length=120)
    start: float = Field(ge=0)
    duration: float = Field(gt=0, le=3600)
    source: ClipSource
    transform: Transform = Field(default_factory=Transform)
    gain_db: float = Field(default=0, ge=-60, le=12)


class Track(BaseModel):
    id: str = Field(min_length=1, max_length=120)
    type: Literal["video", "overlay", "audio"]
    clips: list[Clip] = Field(default_factory=list)


class TimelineSpec(BaseModel):
    version: Literal[1] = 1
    canvas: Canvas = Field(default_factory=Canvas)
    tracks: list[Track] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_graph(self) -> TimelineSpec:
        track_ids = {track.id for track in self.tracks}
        if len(track_ids) != len(self.tracks):
            raise ValueError("track IDs must be unique")
        clip_ids: set[str] = set()
        for track in self.tracks:
            for clip in track.clips:
                if clip.id in clip_ids:
                    raise ValueError(f"clip ID is duplicated: {clip.id}")
                clip_ids.add(clip.id)
                if (
                    isinstance(clip.source, AssetSource)
                    and clip.source.out_seconds is not None
                    and clip.source.out_seconds <= clip.source.in_seconds
                ):
                    raise ValueError(f"asset trim range is invalid: {clip.id}")
        return self

    def checksum(self) -> str:
        """Stable content hash used by build/cache/diff."""
        payload = self.model_dump(mode="json")
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode()).hexdigest()


def legacy_timeline_from_shots(
    shots: Iterable[Mapping[str, object]],
    *,
    canvas: Canvas | None = None,
) -> TimelineSpec:
    """Adapt the old Storyboard/Shot model to a one-track Timeline.

    The adapter preserves ordering and durations.  Each shot becomes a
    ``generated`` clip whose source points at the existing shot ID.
    """
    clips: list[Clip] = []
    cursor = 0.0
    for index, shot in enumerate(shots):
        shot_id = shot.get("id")
        if not isinstance(shot_id, (str, UUID)):
            continue
        duration = shot.get("duration_seconds", 5)
        if not isinstance(duration, (int, float, str)):
            duration = 5
        try:
            seconds = float(duration)
        except (TypeError, ValueError):
            seconds = 5.0
        clips.append(
            Clip(
                id=f"legacy-shot-{index + 1}",
                start=cursor,
                duration=max(0.1, seconds),
                source=GeneratedSource(shot_id=UUID(str(shot_id))),
            )
        )
        cursor += max(0.1, seconds)
    return TimelineSpec(
        canvas=canvas or Canvas(),
        tracks=[Track(id="video-main", type="video", clips=clips)],
    )
