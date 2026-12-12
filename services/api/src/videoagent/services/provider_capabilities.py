"""Provider capability registry for control-video lowering."""

from __future__ import annotations

from videoagent.services.shot_program import ProviderCapabilities

_CAPABILITIES: dict[str, ProviderCapabilities] = {
    "mock": ProviderCapabilities(
        supports_text=True,
        supports_image_reference=True,
        supports_first_last_frame=False,
        supports_control_video=False,
        supports_audio=False,
        max_duration_seconds=30,
    ),
    "pippit": ProviderCapabilities(
        supports_text=True,
        supports_image_reference=True,
        supports_first_last_frame=True,
        supports_control_video=False,
        supports_audio=False,
        max_duration_seconds=30,
    ),
    "wanx": ProviderCapabilities(
        supports_text=True,
        supports_image_reference=True,
        supports_first_last_frame=True,
        supports_control_video=False,
        supports_audio=False,
        max_duration_seconds=15,
    ),
    "happywan": ProviderCapabilities(
        supports_text=True,
        supports_image_reference=True,
        supports_first_last_frame=True,
        supports_control_video=False,
        supports_audio=False,
        max_duration_seconds=45,
    ),
    "comfyui": ProviderCapabilities(
        supports_text=True,
        supports_image_reference=True,
        supports_first_last_frame=True,
        supports_control_video=True,
        supports_audio=False,
        max_duration_seconds=30,
    ),
}


def capabilities_for(provider_name: str) -> ProviderCapabilities:
    return _CAPABILITIES.get(provider_name.lower(), ProviderCapabilities())
