"""Built-in character presets that work without user uploads."""

from __future__ import annotations

import asyncio
import hashlib
import mimetypes
import shutil
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from videoagent.config import Settings
from videoagent.errors import AppError
from videoagent.models import Asset, Character, Project, Storyboard, utcnow
from videoagent.services.storyboards import load_storyboard, record_storyboard_event


@dataclass(frozen=True)
class InternalCharacter:
    id: str
    name: str
    description: str
    prompt_en: str
    files: tuple[str, ...]


CHLOE_LIN = InternalCharacter(
    id="chloe-lin",
    name="Chloe Lin",
    description="A warm, curious creative director with a calm camera presence.",
    prompt_en=(
        "Chloe Lin, a consistent East Asian woman in her early 30s, warm and curious "
        "expression, natural skin texture, understated creative-director wardrobe, "
        "cinematic portrait lighting, stable identity across shots."
    ),
    files=("chloe-100.jpg", "chloe-75.jpg", "chloe-50.png"),
)

TEMPLATES = {CHLOE_LIN.id: CHLOE_LIN}


def internal_character_asset_dir() -> Path:
    return (
        Path(__file__).resolve().parents[5]
        / "apps"
        / "web"
        / "public"
        / "media"
        / "characters"
        / "chloe-lin"
    )


async def apply_internal_character(
    session: AsyncSession,
    *,
    project: Project,
    user_id: UUID,
    template_id: str,
    settings: Settings,
) -> tuple[Storyboard, Character, list[Asset]]:
    template = TEMPLATES.get(template_id)
    if template is None:
        raise AppError(
            status_code=404,
            code="CHARACTER_TEMPLATE_NOT_FOUND",
            message="The internal character was not found.",
        )
    storyboard = await load_storyboard(session, project.id)
    if storyboard is None:
        storyboard = Storyboard(project_id=project.id, version=1)
        session.add(storyboard)
        await session.flush()
    existing = await session.scalars(
        select(Character).where(Character.storyboard_id == storyboard.id)
    )
    next_index = max((character.index for character in existing), default=-1) + 1
    character = Character(
        storyboard_id=storyboard.id,
        index=next_index,
        name=template.name,
        description=template.description,
        prompt_en=template.prompt_en,
        prompt_zh=None,
    )
    session.add(character)
    await session.flush()

    media_dir = Path(settings.media_dir).expanduser().resolve()  # noqa: ASYNC240
    media_dir.mkdir(parents=True, exist_ok=True)
    source_dir = internal_character_asset_dir()
    assets: list[Asset] = []
    for filename in template.files:
        source = source_dir / filename
        if not source.is_file():
            continue
        suffix = source.suffix.lower()
        content_type = mimetypes.guess_type(source.name)[0] or "image/jpeg"
        storage_key = f"internal-characters/{uuid4().hex}{suffix}"
        target = media_dir / storage_key
        target.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(shutil.copyfile, source, target)
        content = await asyncio.to_thread(target.read_bytes)
        asset = Asset(
            owner_id=user_id,
            project_id=project.id,
            kind="upload",
            filename=f"character-{character.id}-{template.id}-{filename}",
            content_type=content_type,
            storage_key=storage_key,
            byte_size=len(content),
            checksum=hashlib.sha256(content).hexdigest(),
            permission="private",
        )
        session.add(asset)
        await session.flush()
        assets.append(asset)
    storyboard.updated_at = utcnow()
    await session.flush()
    refreshed = await load_storyboard(session, project.id)
    if refreshed is None:
        raise RuntimeError("storyboard disappeared after applying a template")
    await record_storyboard_event(
        session,
        project_id=project.id,
        storyboard=refreshed,
        actor_id=user_id,
    )
    await session.commit()
    return refreshed, character, assets
