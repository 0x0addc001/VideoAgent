"""Deterministic timeline manifest and per-clip cache keys.

This module is deliberately independent of FFmpeg.  It turns a validated
TimelineSpec into a small DAG that can be inspected, diffed, and used as a
cache boundary before rendering.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from videoagent.models import Asset, ProjectTimeline, Shot
from videoagent.services.music_library import MUSIC_TRACKS, music_source_dir
from videoagent.services.timeline_ir import (
    AssetSource,
    CompositionSource,
    GeneratedSource,
    MusicSource,
    TextSource,
    TimelineSpec,
)

RENDERER_VERSION = "timeline-p0-v1"


def _digest(payload: Any) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class ManifestNode(BaseModel):
    id: str
    kind: Literal["video", "image", "text", "audio", "output"]
    track_id: str
    clip_id: str | None = None
    cache_key: str
    depends_on: list[str] = Field(default_factory=list)
    parameters: dict[str, Any] = Field(default_factory=dict)


class TimelineManifest(BaseModel):
    version: Literal[1] = 1
    project_id: UUID
    timeline_checksum: str
    renderer_version: str
    duration: float
    canvas: dict[str, Any]
    nodes: list[ManifestNode]
    output_cache_key: str


async def _source_fingerprint(
    session: AsyncSession,
    *,
    project_id: UUID,
    source: GeneratedSource | AssetSource | MusicSource | TextSource | CompositionSource,
) -> str:
    if isinstance(source, CompositionSource):
        return _digest({"composition": str(source.timeline_id)})
    if isinstance(source, TextSource):
        return _digest({"text": source.text, "style": source.style})
    if isinstance(source, MusicSource):
        track = next((item for item in MUSIC_TRACKS if item.id == source.track_id), None)
        if track is None:
            return f"missing-music:{source.track_id}"
        path = music_source_dir() / track.filename
        if not path.is_file():
            return f"missing-music:{source.track_id}"
        return _digest({"music": track.filename, "size": path.stat().st_size})
    if isinstance(source, AssetSource):
        asset = await session.get(Asset, source.asset_id)
        return asset.checksum if asset is not None else f"missing-asset:{source.asset_id}"
    asset = await session.scalar(
        select(Asset)
        .join(Shot, Shot.id == Asset.shot_id)
        .where(
            Asset.project_id == project_id,
            Shot.id == source.shot_id,
            Asset.kind == "generated",
            Asset.deleted_at.is_(None),
        )
        .order_by(Asset.created_at.desc())
    )
    return asset.checksum if asset is not None else f"missing-shot:{source.shot_id}"


async def compile_timeline_manifest(
    session: AsyncSession,
    *,
    project_id: UUID,
    timeline: ProjectTimeline,
) -> TimelineManifest:
    spec = TimelineSpec.model_validate(timeline.spec)
    nodes: list[ManifestNode] = []
    clip_keys: list[str] = []

    for track in spec.tracks:
        for clip in sorted(track.clips, key=lambda item: (item.start, item.id)):
            source_key = await _source_fingerprint(
                session, project_id=project_id, source=clip.source
            )
            if isinstance(clip.source, TextSource):
                kind: Literal["video", "image", "text", "audio"] = "text"
            elif track.type == "audio":
                kind = "audio"
            elif track.type == "overlay" and isinstance(clip.source, AssetSource):
                kind = "image"
            else:
                kind = "video"
            cache_payload = {
                "renderer": RENDERER_VERSION,
                "track": track.id,
                "track_type": track.type,
                "clip": clip.model_dump(mode="json"),
                "source": source_key,
            }
            cache_key = _digest(cache_payload)
            clip_keys.append(cache_key)
            nodes.append(
                ManifestNode(
                    id=f"{track.id}:{clip.id}",
                    kind=kind,
                    track_id=track.id,
                    clip_id=clip.id,
                    cache_key=cache_key,
                    parameters={
                        "start": clip.start,
                        "duration": clip.duration,
                        "source_type": clip.source.type,
                    },
                )
            )

    duration = max(
        (clip.start + clip.duration for track in spec.tracks for clip in track.clips),
        default=0,
    )
    output_key = _digest(
        {
            "renderer": RENDERER_VERSION,
            "timeline": timeline.checksum,
            "clips": clip_keys,
            "duration": duration,
            "canvas": spec.canvas.model_dump(mode="json"),
        }
    )
    nodes.append(
        ManifestNode(
            id="output",
            kind="output",
            track_id="output",
            cache_key=output_key,
            depends_on=[node.id for node in nodes],
            parameters={"duration": duration},
        )
    )
    return TimelineManifest(
        project_id=project_id,
        timeline_checksum=timeline.checksum,
        renderer_version=RENDERER_VERSION,
        duration=duration,
        canvas=spec.canvas.model_dump(mode="json"),
        nodes=nodes,
        output_cache_key=output_key,
    )


def manifest_diff(before: TimelineManifest, after: TimelineManifest) -> dict[str, Any]:
    before_nodes = {node.id: node for node in before.nodes}
    after_nodes = {node.id: node for node in after.nodes}
    added = sorted(set(after_nodes) - set(before_nodes))
    removed = sorted(set(before_nodes) - set(after_nodes))
    changed = sorted(
        node_id
        for node_id in set(before_nodes) & set(after_nodes)
        if before_nodes[node_id].cache_key != after_nodes[node_id].cache_key
    )
    return {
        "before": before.timeline_checksum,
        "after": after.timeline_checksum,
        "added": added,
        "removed": removed,
        "changed": changed,
        "cache_hits": sorted(
            node_id
            for node_id in set(before_nodes) & set(after_nodes)
            if before_nodes[node_id].cache_key == after_nodes[node_id].cache_key
        ),
    }
