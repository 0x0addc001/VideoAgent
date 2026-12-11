"""Alibaba Cloud Model Studio HappyWan video provider.

HappyWan exposes the same async task lifecycle as Wanx, but uses a
workspace-scoped Model Studio domain and supports up to 45 seconds plus
reference media.  The workspace ID is intentionally configuration, never
hard-coded.
"""

from __future__ import annotations

from typing import Any

from videoagent.providers.base import CostEstimate, GenerationRequest
from videoagent.providers.wanx import (
    DEFAULT_RATIO,
    SUPPORTED_RATIOS,
    WanxAPIError,
    WanxVideoProvider,
    image_reference,
    normalize_resolution,
)
from videoagent.services.model_catalog import credits_for

MAX_DURATION_SECONDS = 45


class HappyWanVideoProvider(WanxVideoProvider):
    name = "happywan"

    async def estimate(self, request: GenerationRequest) -> CostEstimate:
        duration = min(MAX_DURATION_SECONDS, max(2, request.duration_seconds))
        return CostEstimate(
            provider=self.name,
            credits=credits_for(self.name, request.model, duration),
            duration_seconds=duration,
        )

    def _payload(self, request: GenerationRequest) -> dict[str, Any]:
        if request.generation_mode not in {"text_to_video", "image_to_video"}:
            raise WanxAPIError(
                f"Unsupported HappyWan generation mode: {request.generation_mode}"
            )
        duration = min(MAX_DURATION_SECONDS, max(2, request.duration_seconds))
        payload: dict[str, Any] = {
            "model": request.model or self._model or "happywan",
            "input": {"prompt": request.prompt},
            "parameters": {
                "duration": duration,
                "ratio": request.aspect_ratio
                if request.aspect_ratio in SUPPORTED_RATIOS
                else DEFAULT_RATIO,
                "prompt_extend": False,
                "watermark": False,
            },
        }
        resolution = normalize_resolution(request.resolution or self._resolution)
        if resolution:
            payload["parameters"]["resolution"] = resolution
        if request.generation_mode == "image_to_video":
            references = list(request.reference_image_paths)
            if not references and request.reference_image_path:
                references = [request.reference_image_path]
            if not references:
                raise WanxAPIError("HappyWan image-to-video requires a reference image.")
            payload["input"]["media"] = [
                {"type": "reference_image", "url": image_reference(path)}
                for path in references[:9]
            ]
        return payload

    @property
    def max_duration_seconds(self) -> int:
        return MAX_DURATION_SECONDS
