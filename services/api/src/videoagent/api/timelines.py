from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from videoagent.api.dependencies import get_current_user, get_session, get_settings
from videoagent.config import Settings
from videoagent.errors import AppError
from videoagent.models import Asset, ProjectTimeline, Shot, Storyboard, User
from videoagent.schemas import TimelineRead, TimelineRenderRead, TimelineUpdate
from videoagent.services.storyboards import load_storyboard, owned_project_or_404
from videoagent.services.timeline_ir import (
    AssetSource,
    GeneratedSource,
    TimelineSpec,
    legacy_timeline_from_shots,
)
from videoagent.services.timeline_render import render_project_timeline

router = APIRouter(prefix="/projects/{project_id}", tags=["timeline"])


def _timeline_read(timeline: ProjectTimeline) -> TimelineRead:
    return TimelineRead(
        project_id=timeline.project_id,
        version=timeline.version,
        checksum=timeline.checksum,
        spec=TimelineSpec.model_validate(timeline.spec),
        updated_at=timeline.updated_at,
    )


async def _validate_sources(
    session: AsyncSession,
    *,
    project_id: UUID,
    spec: TimelineSpec,
) -> None:
    shot_ids = {
        clip.source.shot_id
        for track in spec.tracks
        for clip in track.clips
        if isinstance(clip.source, GeneratedSource)
    }
    if shot_ids:
        owned_shots = set(
            (
                await session.scalars(
                    select(Shot.id)
                    .join(Storyboard, Storyboard.id == Shot.storyboard_id)
                    .where(
                        Storyboard.project_id == project_id,
                        Shot.id.in_(shot_ids),
                    )
                )
            ).all()
        )
        missing = shot_ids - owned_shots
        if missing:
            raise AppError(
                status_code=422,
                code="TIMELINE_SHOT_NOT_FOUND",
                message="The timeline references a shot outside this project.",
            )

    asset_ids = {
        clip.source.asset_id
        for track in spec.tracks
        for clip in track.clips
        if isinstance(clip.source, AssetSource)
    }
    if asset_ids:
        owned_assets = set(
            (
                await session.scalars(
                    select(Asset.id).where(
                        Asset.project_id == project_id,
                        Asset.id.in_(asset_ids),
                        Asset.deleted_at.is_(None),
                    )
                )
            ).all()
        )
        missing = asset_ids - owned_assets
        if missing:
            raise AppError(
                status_code=422,
                code="TIMELINE_ASSET_NOT_FOUND",
                message="The timeline references an asset outside this project.",
            )


@router.get("/timeline", response_model=TimelineRead)
async def get_timeline(
    project_id: UUID,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> TimelineRead:
    await owned_project_or_404(session, project_id, user.id, required_permission="view")
    timeline = await session.scalar(
        select(ProjectTimeline).where(ProjectTimeline.project_id == project_id)
    )
    if timeline is not None:
        return _timeline_read(timeline)

    storyboard = await load_storyboard(session, project_id)
    shots = storyboard.shots if storyboard is not None else []
    spec = legacy_timeline_from_shots(
        {"id": shot.id, "duration_seconds": shot.duration_seconds}
        for shot in shots
    )
    timeline = ProjectTimeline(
        project_id=project_id,
        spec=spec.model_dump(mode="json"),
        checksum=spec.checksum(),
    )
    session.add(timeline)
    await session.commit()
    await session.refresh(timeline)
    return _timeline_read(timeline)


@router.put("/timeline", response_model=TimelineRead)
async def put_timeline(
    project_id: UUID,
    payload: TimelineUpdate,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> TimelineRead:
    await owned_project_or_404(session, project_id, user.id, required_permission="edit")
    await _validate_sources(session, project_id=project_id, spec=payload.spec)

    timeline = await session.scalar(
        select(ProjectTimeline).where(ProjectTimeline.project_id == project_id)
    )
    if timeline is None:
        timeline = ProjectTimeline(project_id=project_id)
        session.add(timeline)
        await session.flush()
    elif payload.expected_version is not None and timeline.version != payload.expected_version:
        raise AppError(
            status_code=409,
            code="TIMELINE_VERSION_CONFLICT",
            message="The timeline was modified by another request.",
        )

    timeline.spec = payload.spec.model_dump(mode="json")
    timeline.checksum = payload.spec.checksum()
    await session.commit()
    await session.refresh(timeline)
    return _timeline_read(timeline)


@router.post("/timeline/render", response_model=TimelineRenderRead, status_code=201)
async def render_timeline(
    project_id: UUID,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> TimelineRenderRead:
    project = await owned_project_or_404(
        session, project_id, user.id, required_permission="edit"
    )
    timeline = await session.scalar(
        select(ProjectTimeline).where(ProjectTimeline.project_id == project_id)
    )
    if timeline is None:
        raise AppError(
            status_code=404,
            code="TIMELINE_NOT_FOUND",
            message="The project timeline was not found.",
        )
    return await render_project_timeline(
        session,
        project=project,
        timeline=timeline,
        settings=settings,
        requested_by=user.id,
    )
