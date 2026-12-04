from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from videoagent.api.dependencies import get_current_user, get_session, get_settings
from videoagent.config import Settings
from videoagent.models import User
from videoagent.schemas import ProjectBuildList, ProjectBuildRead
from videoagent.services.project_builds import (
    create_manifest_build,
    execute_mock_build,
    get_project_build,
    list_project_builds,
)
from videoagent.services.storyboards import owned_project_or_404

router = APIRouter(prefix="/projects/{project_id}/builds", tags=["builds"])


@router.get("", response_model=ProjectBuildList)
async def get_builds(
    project_id: UUID,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> ProjectBuildList:
    await owned_project_or_404(session, project_id, user.id, required_permission="view")
    builds = await list_project_builds(session, project_id=project_id)
    return ProjectBuildList(
        items=[ProjectBuildRead.model_validate(build) for build in builds]
    )


@router.post("", response_model=ProjectBuildRead, status_code=status.HTTP_201_CREATED)
async def create_build(
    project_id: UUID,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> ProjectBuildRead:
    await owned_project_or_404(session, project_id, user.id)
    build = await create_manifest_build(session, project_id=project_id)
    return ProjectBuildRead.model_validate(build)


@router.get("/{build_id}", response_model=ProjectBuildRead)
async def get_build(
    project_id: UUID,
    build_id: UUID,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> ProjectBuildRead:
    await owned_project_or_404(session, project_id, user.id, required_permission="view")
    build = await get_project_build(session, project_id=project_id, build_id=build_id)
    return ProjectBuildRead.model_validate(build)


@router.post("/{build_id}/execute", response_model=ProjectBuildRead)
async def execute_build(
    project_id: UUID,
    build_id: UUID,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> ProjectBuildRead:
    await owned_project_or_404(session, project_id, user.id)
    build = await get_project_build(session, project_id=project_id, build_id=build_id)
    build = await execute_mock_build(session, build=build, settings=settings)
    return ProjectBuildRead.model_validate(build)
