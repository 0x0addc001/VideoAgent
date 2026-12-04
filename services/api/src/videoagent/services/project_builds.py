"""Build manifests for a video project.

Phase 2a creates a deterministic manifest only.  Execution and artifact
materialization come next; the manifest is already the review/rollback unit.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from videoagent.errors import AppError
from videoagent.models import Project, ProjectBuild
from videoagent.services.project_events import project_projection
from videoagent.services.storyboards import load_storyboard


def _cache_key(shot: Any) -> str:
    payload = {
        "shot_id": str(shot.id),
        "index": shot.index,
        "revision": shot.revision,
        "prompt_en": shot.prompt_en,
        "prompt_zh": shot.prompt_zh,
        "duration_seconds": shot.duration_seconds,
        "aspect_ratio": shot.aspect_ratio,
        "generation_mode": shot.generation_mode,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


async def project_manifest(session: AsyncSession, project_id: UUID) -> dict[str, Any]:
    project = await session.get(Project, project_id)
    if project is None:
        raise AppError(
            status_code=404,
            code="PROJECT_NOT_FOUND",
            message="The project was not found.",
        )
    storyboard = await load_storyboard(session, project_id)
    _, project_seq = await project_projection(session, project_id)
    version = storyboard.version if storyboard is not None else 0
    shots = []
    if storyboard is not None:
        for shot in sorted(storyboard.shots, key=lambda item: item.index):
            shots.append(
                {
                    "shot_id": str(shot.id),
                    "index": shot.index,
                    "revision": shot.revision,
                    "cache_key": _cache_key(shot),
                    "duration_seconds": shot.duration_seconds,
                    "aspect_ratio": shot.aspect_ratio,
                    "generation_mode": shot.generation_mode,
                }
            )
    return {
        "project_id": str(project.id),
        "project_seq": project_seq,
        "storyboard_version": version,
        "shots": shots,
        "created_at": datetime.now(UTC).isoformat(),
    }


async def create_manifest_build(
    session: AsyncSession,
    *,
    project_id: UUID,
) -> ProjectBuild:
    manifest = await project_manifest(session, project_id)
    build = ProjectBuild(
        project_id=project_id,
        project_seq=int(manifest["project_seq"]),
        storyboard_version=int(manifest["storyboard_version"]),
        status="planned",
        manifest=manifest,
    )
    session.add(build)
    await session.flush()
    await session.commit()
    await session.refresh(build)
    return build


async def list_project_builds(
    session: AsyncSession,
    *,
    project_id: UUID,
    limit: int = 50,
) -> list[ProjectBuild]:
    result = await session.scalars(
        select(ProjectBuild)
        .where(ProjectBuild.project_id == project_id)
        .order_by(ProjectBuild.created_at.desc())
        .limit(min(max(limit, 1), 100))
    )
    return list(result)


async def get_project_build(
    session: AsyncSession,
    *,
    project_id: UUID,
    build_id: UUID,
) -> ProjectBuild:
    build = await session.scalar(
        select(ProjectBuild).where(
            ProjectBuild.id == build_id,
            ProjectBuild.project_id == project_id,
        )
    )
    if build is None:
        raise AppError(
            status_code=404,
            code="BUILD_NOT_FOUND",
            message="The build was not found.",
        )
    return build
