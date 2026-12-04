from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from videoagent.api.dependencies import get_current_user, get_session, get_settings
from videoagent.config import Settings
from videoagent.models import User
from videoagent.schemas import (
    CharacterRead,
    InternalCharacterApplyRead,
    InternalCharacterRead,
    StoryboardRead,
)
from videoagent.services.internal_characters import CHLOE_LIN, TEMPLATES, apply_internal_character
from videoagent.services.media import asset_read
from videoagent.services.storyboards import owned_project_or_404

router = APIRouter(tags=["internal-characters"])


@router.get("/internal-characters", response_model=list[InternalCharacterRead])
async def list_internal_characters(
    user: Annotated[User, Depends(get_current_user)],
) -> list[InternalCharacterRead]:
    return [
        InternalCharacterRead(
            id=item.id,
            name=item.name,
            description=item.description,
            prompt_en=item.prompt_en,
        )
        for item in TEMPLATES.values()
    ]


@router.post(
    "/projects/{project_id}/characters/from-template",
    response_model=InternalCharacterApplyRead,
    status_code=status.HTTP_201_CREATED,
)
async def apply_character_template(
    project_id: UUID,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> InternalCharacterApplyRead:
    project = await owned_project_or_404(session, project_id, user.id)
    storyboard, character, assets = await apply_internal_character(
        session,
        project=project,
        user_id=user.id,
        template_id=CHLOE_LIN.id,
        settings=settings,
    )
    return InternalCharacterApplyRead(
        storyboard=StoryboardRead.model_validate(storyboard),
        character=CharacterRead.model_validate(character),
        assets=[asset_read(asset) for asset in assets],
    )
