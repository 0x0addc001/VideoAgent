from typing import Literal
from uuid import UUID

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from videoagent.errors import AppError
from videoagent.models import (
    Asset,
    Character,
    Project,
    ProjectCollaborator,
    ProjectState,
    Scene,
    Shot,
    Storyboard,
    utcnow,
)
from videoagent.schemas import CharacterInput, SceneInput, ShotInput, StoryboardRead
from videoagent.services.naming import (
    character_label,
    compact_name,
    is_generic,
    sanitize_name,
)
from videoagent.services.project_events import append_project_event


async def project_access_permission(
    session: AsyncSession,
    project_id: UUID,
    user_id: UUID,
) -> tuple[Project | None, Literal["owner", "edit", "view"] | None]:
    project = await session.get(Project, project_id)
    if project is None or project.state == ProjectState.ARCHIVED.value:
        return None, None
    if project.owner_id == user_id:
        return project, "owner"
    membership = await session.scalar(
        select(ProjectCollaborator).where(
            ProjectCollaborator.project_id == project_id,
            ProjectCollaborator.user_id == user_id,
        )
    )
    if membership is None:
        return project, None
    return project, "edit" if membership.permission == "edit" else "view"


async def owned_project_or_404(
    session: AsyncSession,
    project_id: UUID,
    user_id: UUID,
    *,
    required_permission: Literal["view", "edit", "owner"] = "edit",
) -> Project:
    project, permission = await project_access_permission(session, project_id, user_id)
    if project is None:
        raise AppError(
            status_code=404,
            code="PROJECT_NOT_FOUND",
            message="The project was not found.",
        )
    if permission is None:
        raise AppError(
            status_code=404,
            code="PROJECT_NOT_FOUND",
            message="The project was not found.",
        )
    if required_permission == "owner" and permission != "owner":
        raise AppError(
            status_code=403,
            code="PROJECT_OWNER_REQUIRED",
            message="Only the project owner can perform this action.",
        )
    if required_permission == "edit" and permission == "view":
        raise AppError(
            status_code=403,
            code="PROJECT_EDIT_FORBIDDEN",
            message="This collaboration link only grants view access.",
        )
    return project


async def load_storyboard(
    session: AsyncSession,
    project_id: UUID,
) -> Storyboard | None:
    result = await session.execute(
        select(Storyboard)
        .options(
            selectinload(Storyboard.shots),
            selectinload(Storyboard.characters),
            selectinload(Storyboard.scenes),
        )
        .where(Storyboard.project_id == project_id)
        .execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


async def record_storyboard_event(
    session: AsyncSession,
    *,
    project_id: UUID,
    storyboard: Storyboard,
    actor_id: UUID | None = None,
    event_type: str = "storyboard.replaced",
) -> None:
    payload = {"storyboard": StoryboardRead.model_validate(storyboard).model_dump(mode="json")}
    await append_project_event(
        session,
        project_id=project_id,
        event_type=event_type,
        payload=payload,
        actor_id=actor_id,
    )


async def replace_storyboard(
    session: AsyncSession,
    project_id: UUID,
    shots: list[ShotInput],
    characters: list[CharacterInput] | None = None,
    scenes: list[SceneInput] | None = None,
    *,
    actor_id: UUID | None = None,
) -> Storyboard:
    storyboard = await load_storyboard(session, project_id)
    if storyboard is None:
        storyboard = Storyboard(project_id=project_id, version=1)
        session.add(storyboard)
        await session.flush()
    else:
        storyboard.updated_at = utcnow()
        await session.flush()

    existing_shots = list(
        (
            await session.scalars(
                select(Shot).where(Shot.storyboard_id == storyboard.id).order_by(Shot.index)
            )
        ).all()
    )
    for position, existing_shot in enumerate(existing_shots):
        existing_shot.index = -(position + 1)
    if existing_shots:
        await session.flush()

    if characters is not None:
        existing_characters = list(
            (
                await session.scalars(
                    select(Character).where(Character.storyboard_id == storyboard.id)
                )
            ).all()
        )
        characters_by_name = {
            character.name.strip().casefold(): character for character in existing_characters
        }
        for position, existing_character in enumerate(existing_characters):
            existing_character.index = -(position + 1)
        if existing_characters:
            await session.flush()
        retained_character_ids: set[UUID] = set()
        used_character_names: set[str] = set()
        for index, character_data in enumerate(characters):
            name = (
                character_label(
                    character_data.description,
                    character_data.prompt_zh or "",
                    character_data.prompt_en,
                )
                if is_generic(character_data.name)
                else compact_name(character_data.name)
            ) or "人物"
            if name.casefold() in used_character_names:
                name = f"{name} · {index + 1}"
            used_character_names.add(name.casefold())
            saved_character = characters_by_name.get(name.casefold())
            if saved_character is None:
                saved_character = Character(storyboard_id=storyboard.id)
                session.add(saved_character)
            else:
                retained_character_ids.add(saved_character.id)
            saved_character.index = index
            saved_character.name = name
            saved_character.description = character_data.description
            saved_character.prompt_en = character_data.prompt_en
            saved_character.prompt_zh = character_data.prompt_zh
        for existing_character in existing_characters:
            if existing_character.id not in retained_character_ids:
                await session.delete(existing_character)

    if scenes is not None:
        existing_scenes = list(
            (await session.scalars(select(Scene).where(Scene.storyboard_id == storyboard.id))).all()
        )
        scenes_by_name = {scene.name.strip().casefold(): scene for scene in existing_scenes}
        for position, existing_scene in enumerate(existing_scenes):
            existing_scene.index = -(position + 1)
        if existing_scenes:
            await session.flush()
        retained_scene_ids: set[UUID] = set()
        used_scene_names: set[str] = set()
        for index, scene_data in enumerate(scenes):
            name = sanitize_name(
                scene_data.name,
                location=scene_data.location,
            )
            if name.casefold() in used_scene_names:
                name = f"{name} · {index + 1}"
            used_scene_names.add(name.casefold())
            saved_scene = scenes_by_name.get(name.casefold())
            if saved_scene is None:
                saved_scene = Scene(storyboard_id=storyboard.id)
                session.add(saved_scene)
            else:
                retained_scene_ids.add(saved_scene.id)
            saved_scene.index = index
            saved_scene.name = name
            saved_scene.description = scene_data.description
            saved_scene.location = scene_data.location
            saved_scene.prompt_en = scene_data.prompt_en
            saved_scene.prompt_zh = scene_data.prompt_zh
        for existing_scene in existing_scenes:
            if existing_scene.id not in retained_scene_ids:
                await session.delete(existing_scene)
    retained_shot_ids: set[UUID] = set()
    for index, shot_data in enumerate(shots):
        saved_shot = existing_shots[index] if index < len(existing_shots) else None
        if saved_shot is None:
            saved_shot = Shot(storyboard_id=storyboard.id)
            session.add(saved_shot)
        else:
            retained_shot_ids.add(saved_shot.id)
        saved_shot.index = index
        saved_shot.name = shot_data.name
        saved_shot.description = shot_data.description
        saved_shot.prompt_en = shot_data.prompt_en
        saved_shot.prompt_zh = shot_data.prompt_zh
        saved_shot.duration_seconds = shot_data.duration_seconds
        saved_shot.aspect_ratio = shot_data.aspect_ratio
        saved_shot.generation_mode = shot_data.generation_mode
        saved_shot.status = "ready"
    discarded_shot_ids = [shot.id for shot in existing_shots if shot.id not in retained_shot_ids]
    if discarded_shot_ids:
        await session.execute(
            update(Asset).where(Asset.shot_id.in_(discarded_shot_ids)).values(shot_id=None)
        )
        await session.execute(delete(Shot).where(Shot.id.in_(discarded_shot_ids)))
    await session.flush()
    saved = await load_storyboard(session, project_id)
    if saved is None:
        raise RuntimeError("storyboard disappeared after replacement")
    await record_storyboard_event(
        session,
        project_id=project_id,
        storyboard=saved,
        actor_id=actor_id,
    )
    return saved


async def reorder_storyboard(
    session: AsyncSession,
    project_id: UUID,
    shot_ids: list[UUID],
    *,
    actor_id: UUID | None = None,
) -> Storyboard:
    storyboard = await load_storyboard(session, project_id)
    if storyboard is None:
        raise AppError(
            status_code=404,
            code="STORYBOARD_NOT_FOUND",
            message="This project does not have a storyboard yet.",
        )

    shots_by_id = {shot.id: shot for shot in storyboard.shots}
    if len(shot_ids) != len(set(shot_ids)) or set(shot_ids) != set(shots_by_id):
        raise AppError(
            status_code=422,
            code="INVALID_SHOT_ORDER",
            message="Shot order must contain every shot exactly once.",
        )

    for position, shot_id in enumerate(shot_ids):
        shots_by_id[shot_id].index = -(position + 1)
    await session.flush()
    for position, shot_id in enumerate(shot_ids):
        shots_by_id[shot_id].index = position
    storyboard.updated_at = utcnow()
    await session.flush()

    reordered = await load_storyboard(session, project_id)
    if reordered is None:
        raise RuntimeError("storyboard disappeared after reordering")
    await record_storyboard_event(
        session,
        project_id=project_id,
        storyboard=reordered,
        actor_id=actor_id,
    )
    return reordered
