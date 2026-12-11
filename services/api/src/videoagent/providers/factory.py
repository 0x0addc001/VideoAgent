from videoagent.config import Settings
from videoagent.providers.base import VideoProvider
from videoagent.providers.comfyui import ComfyUIProvider, load_workflow_registry
from videoagent.providers.happywan import HappyWanVideoProvider
from videoagent.providers.mock import MockVideoProvider
from videoagent.providers.pippit import PippitVideoProvider
from videoagent.providers.wanx import WanxVideoProvider


def build_comfyui_provider(settings: Settings) -> ComfyUIProvider:
    return ComfyUIProvider(
        base_url=settings.comfyui_base_url,
        api_key=settings.comfyui_api_key,
        api_key_header=settings.comfyui_api_key_header,
        workflows=load_workflow_registry(
            workflow_dir=settings.comfyui_workflow_dir,
            registry_name=settings.comfyui_workflow_registry,
        ),
        workflow_dir=settings.comfyui_workflow_dir,
        workflow_registry=settings.comfyui_workflow_registry,
        default_model=settings.comfyui_model,
        timeout_seconds=settings.comfyui_timeout_seconds,
        upload_timeout_seconds=settings.comfyui_upload_timeout_seconds,
        credits_per_second=settings.comfyui_credits_per_second,
        default_fps=settings.comfyui_default_fps,
        default_negative_prompt=settings.comfyui_default_negative_prompt,
    )


def happywan_base_url(settings: Settings) -> str | None:
    if settings.happywan_base_url:
        return settings.happywan_base_url.rstrip("/")
    if settings.happywan_workspace_id:
        return (
            f"https://{settings.happywan_workspace_id}."
            f"{settings.happywan_region}.maas.aliyuncs.com"
        )
    return None


def build_happywan_provider(settings: Settings) -> HappyWanVideoProvider:
    base_url = happywan_base_url(settings)
    if not base_url:
        raise ValueError(
            "Set VIDEOAGENT_HAPPYWAN_WORKSPACE_ID or "
            "VIDEOAGENT_HAPPYWAN_BASE_URL before selecting happywan."
        )
    return HappyWanVideoProvider(
        api_key=settings.happywan_api_key or settings.wanx_api_key,
        base_url=base_url,
        model=settings.happywan_model,
        resolution=settings.happywan_resolution,
        timeout_seconds=settings.happywan_timeout_seconds,
    )


def build_video_provider(settings: Settings) -> VideoProvider:
    mode = settings.video_provider.strip().lower()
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
    if mode not in {"auto", "pippit"}:
        raise ValueError(
            "VIDEOAGENT_VIDEO_PROVIDER must be auto, pippit, wanx, "
            "happywan, comfyui, or mock"
        )
    return PippitVideoProvider(
        command=settings.pippit_cli_command,
        model=settings.pippit_video_model,
        resolution=settings.pippit_video_resolution,
        access_key=settings.pippit_access_key,
        timeout_seconds=settings.pippit_timeout_seconds,
    )
