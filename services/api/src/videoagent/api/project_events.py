from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from videoagent.api.dependencies import get_current_user, get_session
from videoagent.models import User
from videoagent.schemas import (
    ProjectEventRead,
    ProjectEventsRead,
    ProjectProjectionRead,
    ProjectRead,
    ProjectSnapshotList,
    ProjectSnapshotRead,
    StoryboardRead,
)
from videoagent.services.project_events import (
    list_project_events,
    list_project_snapshots,
    project_projection,
    save_project_snapshot,
)
from videoagent.services.storyboards import load_storyboard, owned_project_or_404

router = APIRouter(prefix="/projects/{project_id}", tags=["project-events"])


@router.get("/events", response_model=ProjectEventsRead)
async def get_project_events(
    project_id: UUID,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    after: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> ProjectEventsRead:
    await owned_project_or_404(session, project_id, user.id, required_permission="view")
    events = await list_project_events(
        session,
        project_id=project_id,
        after=after,
        limit=limit,
    )
    return ProjectEventsRead(
        items=[ProjectEventRead.model_validate(event) for event in events],
        next_after=events[-1].seq if events else after,
    )


@router.get("/state", response_model=ProjectProjectionRead)
async def get_project_state(
    project_id: UUID,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> ProjectProjectionRead:
    project = await owned_project_or_404(
        session,
        project_id,
        user.id,
        required_permission="view",
    )
    state, last_seq = await project_projection(session, project_id)
    if state.get("project") is None:
        state["project"] = ProjectRead.model_validate(project).model_dump(mode="json")
    if state.get("storyboard") is None:
        storyboard = await load_storyboard(session, project_id)
        if storyboard is not None:
            state["storyboard"] = StoryboardRead.model_validate(storyboard).model_dump(mode="json")
    return ProjectProjectionRead(
        project_id=project_id,
        last_seq=last_seq,
        project=state.get("project"),
        storyboard=state.get("storyboard"),
    )


@router.get("/snapshots", response_model=ProjectSnapshotList)
async def get_project_snapshots(
    project_id: UUID,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> ProjectSnapshotList:
    await owned_project_or_404(session, project_id, user.id, required_permission="view")
    snapshots = await list_project_snapshots(session, project_id=project_id)
    return ProjectSnapshotList(
        items=[ProjectSnapshotRead.model_validate(snapshot) for snapshot in snapshots]
    )


@router.post(
    "/snapshots",
    response_model=ProjectSnapshotRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_project_snapshot(
    project_id: UUID,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> ProjectSnapshotRead:
    await owned_project_or_404(session, project_id, user.id)
    state, last_seq = await project_projection(session, project_id)
    snapshot = await save_project_snapshot(
        session,
        project_id=project_id,
        state=state,
        seq=last_seq,
    )
    await session.commit()
    await session.refresh(snapshot)
    return ProjectSnapshotRead.model_validate(snapshot)
