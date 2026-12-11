import re

from sqlalchemy.ext.asyncio import AsyncSession

from videoagent.config import Settings
from videoagent.errors import AppError
from videoagent.models import Project, User
from videoagent.providers.base import VideoProvider
from videoagent.providers.factory import build_comfyui_provider, build_happywan_provider
from videoagent.providers.kling import KlingVideoProvider
from videoagent.providers.kling_cli import KlingCLIVideoProvider
from videoagent.providers.mcp_client import StreamableHTTPToolClient
from videoagent.providers.mock import MockVideoProvider
from videoagent.providers.oauth import KlingOAuthGateway
from videoagent.providers.pippit import PippitVideoProvider
from videoagent.providers.wanx import WanxVideoProvider
from videoagent.services.model_catalog import resolve_model_id
from videoagent.services.provider_credentials import resolve_kling_access_token


async def resolve_video_provider(
    session: AsyncSession,
    *,
    user: User,
    settings: Settings,
    gateway: KlingOAuthGateway,
    allow_mock: bool,
    fallback: VideoProvider | None = None,
) -> VideoProvider:
    mode = settings.video_provider.lower()
    if mode == "mock":
        return MockVideoProvider()

    if mode == "comfyui":
        return build_comfyui_provider(settings)

    if mode == "happywan":
        return build_happywan_provider(settings)

    if mode in {"wanx", "dashscope"}:
        return WanxVideoProvider(
            api_key=settings.wanx_api_key,
            base_url=settings.wanx_base_url,
            model=settings.wanx_model,
            resolution=settings.wanx_resolution,
            timeout_seconds=settings.wanx_timeout_seconds,
        )

    if settings.kling_backend.lower() == "cli":
        return KlingCLIVideoProvider(
            command=settings.kling_cli_command,
            timeout_seconds=settings.kling_cli_timeout_seconds,
        )

    token = await resolve_kling_access_token(
        session,
        user_id=user.id,
        settings=settings,
        gateway=gateway,
    )
    if token is None:
        if allow_mock and mode == "auto":
            return fallback or MockVideoProvider()
        raise AppError(
            status_code=409,
            code="KLING_NOT_CONNECTED",
            message="Connect a Kling account before generating.",
        )

    client = StreamableHTTPToolClient(settings.kling_mcp_url, token)
    return KlingVideoProvider(client)


def selected_project_model(project: Project) -> tuple[str | None, str | None]:
    match = re.search(
        r"(?:^|·\s*)(Kling|Pippit|Wanx|HappyWan|ComfyUI|Comfyui)/([^·\n]+)",
        project.brief,
    )
    if match is None:
        return None, None
    provider = match.group(1).lower()
    return provider, resolve_model_id(provider, match.group(2))


async def resolve_project_provider(
    session: AsyncSession,
    *,
    user: User,
    project: Project,
    settings: Settings,
    default_provider: VideoProvider,
    gateway: KlingOAuthGateway,
    provider_override: str | None = None,
    model_override: str | None = None,
) -> tuple[VideoProvider, str | None]:
    """Resolve project-level Provider/Model tags, falling back to the default."""
    provider_name, model = selected_project_model(project)
    if provider_override:
        provider_name = provider_override.strip().lower()
    if model_override:
        model = model_override
    if settings.video_provider.lower() == "mock":
        return default_provider, None
    if provider_name == "pippit":
        if default_provider.name != "pippit":
            return (
                PippitVideoProvider(
                    command=settings.pippit_cli_command,
                    model=settings.pippit_video_model,
                    resolution=settings.pippit_video_resolution,
                    access_key=settings.pippit_access_key,
                    timeout_seconds=settings.pippit_timeout_seconds,
                ),
                model,
            )
        return default_provider, model
    if provider_name == "happywan":
        return build_happywan_provider(settings), model
    if provider_name == "comfyui":
        return build_comfyui_provider(settings), model
    if provider_name == "wanx":
        if default_provider.name != "wanx":
            return (
                WanxVideoProvider(
                    api_key=settings.wanx_api_key,
                    base_url=settings.wanx_base_url,
                    model=settings.wanx_model,
                    resolution=settings.wanx_resolution,
                    timeout_seconds=settings.wanx_timeout_seconds,
                ),
                model,
            )
        return default_provider, model
    if provider_name != "kling":
        return default_provider, None
    provider = await resolve_video_provider(
        session,
        user=user,
        settings=settings,
        gateway=gateway,
        allow_mock=False,
    )
    return provider, model
