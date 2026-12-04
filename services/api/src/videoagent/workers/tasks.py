import asyncio
from typing import Any
from uuid import UUID

from videoagent.config import get_settings
from videoagent.db import Database
from videoagent.models import GenerationJob, Project, ProjectBuild, User, utcnow
from videoagent.providers.factory import build_video_provider
from videoagent.providers.oauth import build_kling_oauth_gateway
from videoagent.services.generation_jobs import refresh_generation_job
from videoagent.services.project_builds import execute_provider_build
from videoagent.services.provider_resolver import resolve_project_provider, resolve_video_provider
from videoagent.workers.celery_app import celery_app


async def _refresh_once(job_id: UUID) -> bool:
    settings = get_settings()
    database = Database(settings)
    provider = build_video_provider(settings)
    try:
        async with database.session() as session:
            job = await session.get(GenerationJob, job_id)
            if job is None or job.status in {"succeeded", "failed", "cancelled"}:
                return True
            if job.provider == "kling":
                project = await session.get(Project, job.project_id)
                user = await session.get(User, project.owner_id) if project is not None else None
                if user is None:
                    return True
                provider = await resolve_video_provider(
                    session,
                    user=user,
                    settings=settings,
                    gateway=build_kling_oauth_gateway(settings),
                    allow_mock=False,
                )
            return await refresh_generation_job(session, job, provider, settings)
    finally:
        await database.dispose()


@celery_app.task(  # type: ignore[untyped-decorator]
    bind=True,
    name="videoagent.poll_generation_job",
    max_retries=None,
)
def poll_generation_job(self: Any, job_id: str) -> str:
    completed = asyncio.run(_refresh_once(UUID(job_id)))
    if completed:
        return "completed"
    settings = get_settings()
    countdown = min(
        settings.celery_poll_interval_seconds * (2 ** min(self.request.retries, 4)),
        120,
    )
    raise self.retry(countdown=countdown)


async def _execute_project_build(
    build_id: UUID,
    user_id: UUID,
    regenerate_shot_ids: list[UUID] | None = None,
) -> str:
    settings = get_settings()
    database = Database(settings)
    provider = build_video_provider(settings)
    try:
        async with database.session() as session:
            build = await session.get(ProjectBuild, build_id)
            user = await session.get(User, user_id)
            if build is None or user is None:
                return "missing"
            project = await session.get(Project, build.project_id)
            if project is None:
                return "missing"
            provider, resolved_model = await resolve_project_provider(
                session,
                user=user,
                project=project,
                settings=settings,
                default_provider=provider,
                gateway=build_kling_oauth_gateway(settings),
            )
            try:
                await execute_provider_build(
                    session,
                    build=build,
                    provider=provider,
                    settings=settings,
                    user_id=user_id,
                    regenerate_shot_ids=set(regenerate_shot_ids or []),
                    resolved_model=resolved_model,
                )
            except Exception as exc:
                build.status = "failed"
                build.manifest = {**build.manifest, "error": str(exc)[:500]}
                build.updated_at = utcnow()
                await session.commit()
            return build.status
    finally:
        await database.dispose()


@celery_app.task(  # type: ignore[untyped-decorator]
    bind=True,
    name="videoagent.execute_project_build",
    max_retries=0,
)
def execute_project_build(
    self: Any,
    build_id: str,
    user_id: str,
    regenerate_shot_ids: list[str] | None = None,
) -> str:
    return asyncio.run(
        _execute_project_build(
            UUID(build_id),
            UUID(user_id),
            [UUID(item) for item in (regenerate_shot_ids or [])],
        )
    )
