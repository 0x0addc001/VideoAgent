import html
import json
from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, status
from fastapi.responses import FileResponse, HTMLResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from videoagent.api.dependencies import (
    get_current_user,
    get_kling_gateway,
    get_session,
    get_settings,
    get_video_provider,
)
from videoagent.config import Settings
from videoagent.errors import AppError
from videoagent.models import BuildArtifact, User
from videoagent.providers.base import VideoProvider
from videoagent.providers.oauth import KlingOAuthGateway
from videoagent.schemas import (
    BuildDiffRead,
    BuildExecutionApproval,
    ProjectBuildList,
    ProjectBuildRead,
)
from videoagent.services.project_builds import (
    build_diff,
    create_manifest_build,
    execute_provider_build,
    get_project_build,
    list_project_builds,
)
from videoagent.services.provider_resolver import resolve_project_provider
from videoagent.services.storyboards import owned_project_or_404, project_access_permission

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
    provider: Annotated[VideoProvider, Depends(get_video_provider)],
    gateway: Annotated[KlingOAuthGateway, Depends(get_kling_gateway)],
    payload: BuildExecutionApproval,
) -> ProjectBuildRead:
    project = await owned_project_or_404(session, project_id, user.id)
    if not payload.approved:
        raise AppError(
            status_code=409,
            code="BUILD_APPROVAL_REQUIRED",
            message="Explicit approval is required before executing a build.",
        )
    build = await get_project_build(session, project_id=project_id, build_id=build_id)
    if settings.celery_enabled:
        build.status = "queued"
        await session.commit()
        await session.refresh(build)
        try:
            from videoagent.workers.tasks import execute_project_build

            execute_project_build.delay(
                str(build.id),
                str(user.id),
                [str(item) for item in payload.regenerate_shot_ids],
            )
        except Exception as exc:
            build.status = "failed"
            build.manifest = {**build.manifest, "error": f"Could not enqueue build: {exc}"}
            await session.commit()
        return ProjectBuildRead.model_validate(build)
    provider, resolved_model = await resolve_project_provider(
        session,
        user=user,
        project=project,
        settings=settings,
        default_provider=provider,
        gateway=gateway,
    )
    build = await execute_provider_build(
        session,
        build=build,
        provider=provider,
        settings=settings,
        user_id=user.id,
        regenerate_shot_ids=set(payload.regenerate_shot_ids),
        resolved_model=resolved_model,
    )
    return ProjectBuildRead.model_validate(build)


@router.get("/{build_id}/diff", response_model=BuildDiffRead)
async def get_build_diff(
    project_id: UUID,
    build_id: UUID,
    against: UUID,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> BuildDiffRead:
    await owned_project_or_404(session, project_id, user.id, required_permission="view")
    diff = await build_diff(
        session,
        project_id=project_id,
        base_build_id=against,
        target_build_id=build_id,
    )
    return BuildDiffRead.model_validate(diff)


@router.get("/{build_id}/preview", response_class=HTMLResponse)
async def preview_build(
    project_id: UUID,
    build_id: UUID,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> HTMLResponse:
    await owned_project_or_404(
        session,
        project_id,
        user.id,
        required_permission="view",
    )
    _, permission = await project_access_permission(session, project_id, user.id)
    can_edit = permission in {"owner", "edit"}
    build = await get_project_build(session, project_id=project_id, build_id=build_id)
    raw_artifacts = build.manifest.get("artifacts", [])
    artifact_items = raw_artifacts if isinstance(raw_artifacts, list) else []
    artifacts = {
        str(item.get("shot_id")): item
        for item in artifact_items
        if isinstance(item, dict)
    }
    rows = []
    raw_shots = build.manifest.get("shots", [])
    shots = raw_shots if isinstance(raw_shots, list) else []
    for shot in shots:
        if not isinstance(shot, dict):
            continue
        shot_id = str(shot.get("shot_id", ""))
        artifact = artifacts.get(shot_id)
        download = (
            f'<a href="./artifacts/{html.escape(str(artifact["artifact_id"]))}">Download MP4</a>'
            if artifact
            else '<span class="muted">No artifact</span>'
        )
        regenerate = (
            f'<button type="button" onclick="regenerate(\'{html.escape(shot_id)}\')">'
            "Regenerate</button>"
            if can_edit
            else ""
        )
        rows.append(
            "<tr>"
            f"<td>{html.escape(str(shot.get('index', '')))}</td>"
            f"<td><code>{html.escape(shot_id)}</code></td>"
            f"<td>{html.escape(str(shot.get('cache_key', ''))[:16])}…</td>"
            f"<td>{html.escape(str(shot.get('duration_seconds', '')))}s</td>"
            f"<td>{html.escape(str(shot.get('aspect_ratio', '')))}</td>"
            f"<td>{download} {regenerate}</td>"
            "</tr>"
        )

    builds = await list_project_builds(session, project_id=project_id)
    previous = None
    for index, candidate in enumerate(builds):
        if candidate.id == build.id and index + 1 < len(builds):
            previous = builds[index + 1]
            break
    diff_html = ""
    if previous is not None:
        diff = await build_diff(
            session,
            project_id=project_id,
            base_build_id=previous.id,
            target_build_id=build.id,
        )
        changed = diff["changed"] if isinstance(diff["changed"], list) else []
        added = diff["added"] if isinstance(diff["added"], list) else []
        removed = diff["removed"] if isinstance(diff["removed"], list) else []
        diff_html = f"""
        <h2>Build diff</h2>
        <p class="muted">Compared with build <code>{html.escape(str(previous.id))}</code></p>
        <p>Changed: <strong>{len(changed)}</strong> · Added: <strong>{len(added)}</strong>
        · Removed: <strong>{len(removed)}</strong>
        · Cache hits: <strong>{diff["cache_hits"]}</strong>
        · Provider calls: <strong>{diff["provider_calls"]}</strong></p>
        """

    error = build.manifest.get("error")
    error_html = f'<p class="error">{html.escape(str(error))}</p>' if error else ""
    project_id_json = json.dumps(str(project_id))
    build_id_json = json.dumps(str(build.id))
    page = f"""<!doctype html>
<html lang="en"><meta charset="utf-8"><title>Build {html.escape(str(build.id))}</title>
<style>
body {{
  font-family: system-ui, sans-serif;
  max-width: 1100px;
  margin: 40px auto;
  padding: 0 20px;
  background: #f7f4e9;
  color: #1c1a16;
}}
table {{ border-collapse: collapse; width: 100%; background: #fff; }}
th, td {{ padding: 10px; border-bottom: 1px solid #ddd; text-align: left; }}
code {{ font-size: 12px; }}
.muted {{ color: #777; }}
.error {{ padding: 12px; background: #fee; color: #a00; }}
button {{ padding: 5px 9px; cursor: pointer; }}
</style>
<h1>Build preview</h1>
<p>Status: <strong>{html.escape(build.status)}</strong> · project seq {build.project_seq}
· storyboard v{build.storyboard_version}</p>
{error_html}
{diff_html}
<table>
<thead><tr><th>#</th><th>Shot</th><th>Cache key</th>
<th>Duration</th><th>Ratio</th><th>Artifact</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table>
<script>
const projectId = {project_id_json};
const buildId = {build_id_json};
async function regenerate(shotId) {{
  if (!confirm("Regenerate this shot with the same prompt? This may consume credits.")) return;
  const created = await fetch(`/api/v1/projects/${{projectId}}/builds`, {{
    method: "POST", credentials: "include"
  }});
  if (!created.ok) {{ alert("Could not create a build."); return; }}
  const next = await created.json();
  const executed = await fetch(`/api/v1/projects/${{projectId}}/builds/${{next.id}}/execute`, {{
    method: "POST",
    credentials: "include",
    headers: {{ "Content-Type": "application/json" }},
    body: JSON.stringify({{ approved: true, regenerate_shot_ids: [shotId] }})
  }});
  if (!executed.ok) {{ alert("Could not start regeneration."); return; }}
  window.location.href = `/api/v1/projects/${{projectId}}/builds/${{next.id}}/preview`;
}}
</script>
</html>"""
    return HTMLResponse(page)


@router.get("/{build_id}/artifacts/{artifact_id}")
async def get_build_artifact(
    project_id: UUID,
    build_id: UUID,
    artifact_id: UUID,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> FileResponse:
    await owned_project_or_404(session, project_id, user.id, required_permission="view")
    await get_project_build(session, project_id=project_id, build_id=build_id)
    artifact = await session.scalar(
        select(BuildArtifact).where(
            BuildArtifact.id == artifact_id,
            BuildArtifact.build_id == build_id,
        )
    )
    if artifact is None:
        raise AppError(
            status_code=404,
            code="BUILD_ARTIFACT_NOT_FOUND",
            message="The build artifact was not found.",
        )
    root = Path(settings.media_dir).expanduser().resolve()  # noqa: ASYNC240
    path = (root / artifact.storage_key).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise AppError(
            status_code=404,
            code="BUILD_ARTIFACT_NOT_FOUND",
            message="The build artifact file is missing.",
        )
    return FileResponse(
        path,
        media_type="video/mp4",
        filename=f"{artifact.id}.mp4",
    )
