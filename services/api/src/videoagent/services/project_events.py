"""Append-only project event log and projection helpers.

The relational tables remain the current working set.  This module adds an
immutable history beside them; Phase 1 deliberately records full storyboard
snapshots as events so replay stays simple and lossless.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from videoagent.models import Project, ProjectEvent, ProjectSnapshot
from videoagent.schemas import ProjectRead


async def append_project_event(
    session: AsyncSession,
    *,
    project_id: UUID,
    event_type: str,
    payload: dict[str, Any],
    actor_id: UUID | None = None,
    actor_type: str = "user",
    schema_version: int = 1,
) -> ProjectEvent:
    last_seq = await session.scalar(
        select(func.max(ProjectEvent.seq)).where(ProjectEvent.project_id == project_id)
    )
    event = ProjectEvent(
        project_id=project_id,
        seq=(last_seq or 0) + 1,
        type=event_type,
        actor_id=actor_id,
        actor_type=actor_type,
        payload=payload,
        schema_version=schema_version,
    )
    session.add(event)
    await session.flush()
    return event


async def list_project_events(
    session: AsyncSession,
    *,
    project_id: UUID,
    after: int = 0,
    limit: int = 500,
) -> list[ProjectEvent]:
    result = await session.scalars(
        select(ProjectEvent)
        .where(ProjectEvent.project_id == project_id, ProjectEvent.seq > after)
        .order_by(ProjectEvent.seq)
        .limit(min(max(limit, 1), 500))
    )
    return list(result)


def fold_project_events(events: list[ProjectEvent]) -> dict[str, Any]:
    """Fold events into a serializable project projection."""
    state: dict[str, Any] = {"project": None, "storyboard": None}
    for event in events:
        payload = event.payload or {}
        if event.type == "project.created":
            state["project"] = payload.get("project")
        elif event.type == "project.updated":
            current = dict(state.get("project") or {})
            project_update = payload.get("project")
            if isinstance(project_update, dict):
                current.update(project_update)
            state["project"] = current
        elif event.type == "storyboard.replaced":
            state["storyboard"] = payload.get("storyboard")
    return state


async def project_projection(session: AsyncSession, project_id: UUID) -> tuple[dict[str, Any], int]:
    snapshot = await session.scalar(
        select(ProjectSnapshot)
        .where(ProjectSnapshot.project_id == project_id)
        .order_by(ProjectSnapshot.seq.desc())
        .limit(1)
    )
    after = snapshot.seq if snapshot is not None else 0
    state = dict(snapshot.state) if snapshot is not None else {"project": None, "storyboard": None}
    events = await list_project_events(session, project_id=project_id, after=after, limit=500)
    folded = fold_project_events(events)
    if folded.get("project") is not None:
        state["project"] = folded["project"]
    if folded.get("storyboard") is not None:
        state["storyboard"] = folded["storyboard"]
    last_seq = max([after, *(event.seq for event in events)], default=after)
    return state, last_seq


async def save_project_snapshot(
    session: AsyncSession,
    *,
    project_id: UUID,
    state: dict[str, Any],
    seq: int,
    state_version: int = 1,
) -> ProjectSnapshot:
    snapshot = ProjectSnapshot(
        project_id=project_id,
        seq=seq,
        state=state,
        state_version=state_version,
    )
    session.add(snapshot)
    await session.flush()
    return snapshot


async def backfill_project_events(session: AsyncSession, project_id: UUID) -> int:
    """Create an initial event stream for a pre-event-sourcing project."""
    existing = await session.scalar(
        select(ProjectEvent.id).where(ProjectEvent.project_id == project_id).limit(1)
    )
    if existing is not None:
        return 0
    project = await session.get(Project, project_id)
    if project is None:
        return 0
    await append_project_event(
        session,
        project_id=project_id,
        event_type="project.created",
        payload={"project": ProjectRead.model_validate(project).model_dump(mode="json")},
        actor_id=project.owner_id,
    )
    from videoagent.services.storyboards import load_storyboard, record_storyboard_event

    storyboard = await load_storyboard(session, project_id)
    if storyboard is not None:
        await record_storyboard_event(
            session,
            project_id=project_id,
            storyboard=storyboard,
            actor_id=project.owner_id,
        )
    return 2 if storyboard is not None else 1


async def list_project_snapshots(
    session: AsyncSession,
    *,
    project_id: UUID,
    limit: int = 20,
) -> list[ProjectSnapshot]:
    result = await session.scalars(
        select(ProjectSnapshot)
        .where(ProjectSnapshot.project_id == project_id)
        .order_by(ProjectSnapshot.seq.desc())
        .limit(min(max(limit, 1), 100))
    )
    return list(result)
