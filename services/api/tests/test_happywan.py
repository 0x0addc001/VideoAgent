import json
from uuid import uuid4

import httpx
import pytest

from videoagent.providers.base import GenerationRequest
from videoagent.providers.happywan import HappyWanVideoProvider


@pytest.mark.unit
async def test_happywan_supports_45_seconds_and_reference_media(tmp_path):
    requests: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content or b"{}")
        requests.append({"method": request.method, "payload": payload})
        if request.method == "POST":
            return httpx.Response(200, json={"output": {"task_id": "task-1"}})
        return httpx.Response(
            200,
            json={
                "output": {
                    "task_status": "SUCCEEDED",
                    "video_url": "https://example.com/host.mp4",
                }
            },
        )

    image = tmp_path / "chloe.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\nchloe")
    provider = HappyWanVideoProvider(
        api_key="test-key",
        base_url="https://workspace.cn-hongkong.maas.aliyuncs.com",
        model="happywan",
        resolution="720P",
        transport=httpx.MockTransport(handler),
    )
    request = GenerationRequest(
        shot_id=uuid4(),
        prompt="Chloe Lin introduces today's AI Breakfast papers.",
        duration_seconds=45,
        aspect_ratio="16:9",
        generation_mode="image_to_video",
        model="happywan",
        reference_image_paths=[str(image)],
    )
    estimate = await provider.estimate(request)
    assert estimate.duration_seconds == 45

    submitted = await provider.submit(request)
    assert submitted.status == "submitted"
    body = requests[0]["payload"]
    assert body["model"] == "happywan"
    assert body["parameters"]["duration"] == 45
    assert body["parameters"]["resolution"] == "720P"
    assert body["input"]["media"][0]["type"] == "reference_image"

    completed = await provider.status(submitted.task_id)
    assert completed.status == "succeeded"
    assert completed.result_url == "https://example.com/host.mp4"


def test_happywan_derives_workspace_endpoint_from_id():
    from videoagent.config import Settings
    from videoagent.providers.factory import happywan_base_url

    settings = Settings(
        happywan_workspace_id="ws-demo",
        happywan_region="cn-hongkong",
        happywan_base_url=None,
    )
    assert happywan_base_url(settings) == (
        "https://ws-demo.cn-hongkong.maas.aliyuncs.com"
    )
