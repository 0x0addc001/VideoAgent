from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Response
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.exc import StaleDataError

from videoagent.api.dependencies import get_current_user, get_session
from videoagent.errors import AppError
from videoagent.models import User, utcnow
from videoagent.schemas import (
    CharacterRead,
    CharacterUpdate,
    SceneRead,
    SceneUpdate,
    ShotRead,
    ShotUpdate,
    StoryboardRead,
    StoryboardReorder,
    StoryboardReplace,
)
from videoagent.services.storyboards import (
    load_storyboard,
    owned_project_or_404,
    record_storyboard_event,
)
from videoagent.services.storyboards import reorder_storyboard as reorder_storyboard_service
from videoagent.services.storyboards import replace_storyboard as replace_storyboard_service

router = APIRouter(prefix="/projects/{project_id}/storyboard", tags=["storyboards"])


async def _commit_with_conflict(session: AsyncSession) -> None:
    try:
        await session.commit()
    except StaleDataError as exc:
        await session.rollback()
        raise AppError(
            status_code=409,
            code="STORYBOARD_VERSION_CONFLICT",
            message="This storyboard changed while saving. Reload and retry.",
        ) from exc


def _expected_storyboard_version(if_match: str | None) -> int | None:
    if not if_match or if_match.strip() == "*":
        return None
    value = if_match.strip()
    if value.startswith("W/"):
        value = value[2:]
    value = value.strip('"').lstrip("vV")
    if not value.isdigit():
        raise AppError(
            status_code=400,
            code="INVALID_IF_MATCH",
            message='If-Match must be a storyboard version such as "v3".',
        )
    return int(value)


def _require_entity_version(
    entity: object,
    storyboard: object | None,
    if_match: str | None,
    prefix: str,
) -> None:
    if not if_match or if_match.strip() == "*":
        return
    value = if_match.strip().removeprefix("W/").strip('"')
    if value[:1].lower() == "v":
        _require_storyboard_version(storyboard, if_match)
        return
    if value.startswith(prefix) and value[len(prefix) :].isdigit():
        expected = int(value[len(prefix) :])
        current = getattr(entity, "revision", 0)
        if expected != current:
            raise AppError(
                status_code=409,
                code="STORYBOARD_ENTITY_CONFLICT",
                message=(
                    f"Entity changed (expected {prefix}{expected}, "
                    f"current {prefix}{current}). Reload and retry."
                ),
            )
        return
    raise AppError(
        status_code=400,
        code="INVALID_IF_MATCH",
        message=f"If-Match must be a storyboard or {prefix} revision ETag.",
    )


def _require_storyboard_version(
    storyboard: object | None,
    if_match: str | None,
) -> None:
    expected = _expected_storyboard_version(if_match)
    if expected is None:
        return
    current = getattr(storyboard, "version", 0) if storyboard is not None else 0
    if expected != current:
        raise AppError(
            status_code=409,
            code="STORYBOARD_VERSION_CONFLICT",
            message=(
                f"Storyboard changed (expected v{expected}, current v{current}). "
                "Reload and retry."
            ),
        )


@router.get("", response_model=StoryboardRead)
async def get_storyboard(
    project_id: UUID,
    response: Response,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> StoryboardRead:
    await owned_project_or_404(
        session,
        project_id,
        user.id,
        required_permission="view",
    )
    storyboard = await load_storyboard(session, project_id)
    if storyboard is None:
        raise AppError(
            status_code=404,
            code="STORYBOARD_NOT_FOUND",
            message="This project does not have a storyboard yet.",
        )
    response.headers["ETag"] = f'"v{storyboard.version}"'
    return StoryboardRead.model_validate(storyboard)


@router.put("", response_model=StoryboardRead)
async def replace_storyboard(
    project_id: UUID,
    payload: StoryboardReplace,
    response: Response,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> StoryboardRead:
    await owned_project_or_404(session, project_id, user.id)
    current = await load_storyboard(session, project_id)
    _require_storyboard_version(current, if_match)
    storyboard = await replace_storyboard_service(
        session,
        project_id,
        payload.shots,
        payload.characters,
        payload.scenes,
        actor_id=user.id,
    )
    await _commit_with_conflict(session)
    response.headers["ETag"] = f'"v{storyboard.version}"'
    return StoryboardRead.model_validate(storyboard)


@router.patch("/order", response_model=StoryboardRead)
async def reorder_storyboard(
    project_id: UUID,
    payload: StoryboardReorder,
    response: Response,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> StoryboardRead:
    await owned_project_or_404(session, project_id, user.id)
    current = await load_storyboard(session, project_id)
    _require_storyboard_version(current, if_match)
    storyboard = await reorder_storyboard_service(
        session,
        project_id,
        payload.shot_ids,
        actor_id=user.id,
    )
    await _commit_with_conflict(session)
    response.headers["ETag"] = f'"v{storyboard.version}"'
    return StoryboardRead.model_validate(storyboard)


@router.patch("/shots/{shot_id}", response_model=ShotRead)
async def update_shot(
    project_id: UUID,
    shot_id: UUID,
    payload: ShotUpdate,
    response: Response,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> ShotRead:
    await owned_project_or_404(session, project_id, user.id)
    storyboard = await load_storyboard(session, project_id)
    shot = (
        next(
            (item for item in storyboard.shots if item.id == shot_id),
            None,
        )
        if storyboard is not None
        else None
    )
    if shot is None:
        raise AppError(
            status_code=404,
            code="SHOT_NOT_FOUND",
            message="The shot was not found.",
        )
    _require_entity_version(shot, storyboard, if_match, "s")
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(shot, field, value)
    if storyboard is not None:
        storyboard.updated_at = utcnow()
    await session.flush()
    saved = await load_storyboard(session, project_id)
    if saved is not None:
        await record_storyboard_event(
            session,
            project_id=project_id,
            storyboard=saved,
            actor_id=user.id,
        )
    await _commit_with_conflict(session)
    await session.refresh(shot)
    response.headers["ETag"] = f'"v{saved.version if saved is not None else 0}"'
    return ShotRead.model_validate(shot)


@router.patch("/characters/{character_id}", response_model=CharacterRead)
async def update_character(
    project_id: UUID,
    character_id: UUID,
    payload: CharacterUpdate,
    response: Response,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> CharacterRead:
    await owned_project_or_404(session, project_id, user.id)
    storyboard = await load_storyboard(session, project_id)
    character = (
        next(
            (item for item in storyboard.characters if item.id == character_id),
            None,
        )
        if storyboard is not None
        else None
    )
    if character is None:
        raise AppError(
            status_code=404,
            code="CHARACTER_NOT_FOUND",
            message="The character was not found.",
        )
    _require_entity_version(character, storyboard, if_match, "c")
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(character, field, value)
    if storyboard is not None:
        storyboard.updated_at = utcnow()
    await session.flush()
    saved = await load_storyboard(session, project_id)
    if saved is not None:
        await record_storyboard_event(
            session,
            project_id=project_id,
            storyboard=saved,
            actor_id=user.id,
        )
    await _commit_with_conflict(session)
    await session.refresh(character)
    response.headers["ETag"] = f'"v{saved.version if saved is not None else 0}"'
    return CharacterRead.model_validate(character)


@router.patch("/scenes/{scene_id}", response_model=SceneRead)
async def update_scene(
    project_id: UUID,
    scene_id: UUID,
    payload: SceneUpdate,
    response: Response,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> SceneRead:
    await owned_project_or_404(session, project_id, user.id)
    storyboard = await load_storyboard(session, project_id)
    scene = (
        next((item for item in storyboard.scenes if item.id == scene_id), None)
        if storyboard is not None
        else None
    )
    if scene is None:
        raise AppError(
            status_code=404,
            code="SCENE_NOT_FOUND",
            message="The scene was not found.",
        )
    _require_entity_version(scene, storyboard, if_match, "sc")
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(scene, field, value)
    if storyboard is not None:
        storyboard.updated_at = utcnow()
    await session.flush()
    saved = await load_storyboard(session, project_id)
    if saved is not None:
        await record_storyboard_event(
            session,
            project_id=project_id,
            storyboard=saved,
            actor_id=user.id,
        )
    await _commit_with_conflict(session)
    await session.refresh(scene)
    response.headers["ETag"] = f'"v{saved.version if saved is not None else 0}"'
    return SceneRead.model_validate(scene)
