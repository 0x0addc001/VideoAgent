import pytest

from tests.conftest import register


async def setup_project(client):
    assert (await register(client)).status_code == 201
    project = (
        await client.post(
            "/api/v1/projects",
            json={"title": "Timeline film", "brief": "A two shot film"},
        )
    ).json()
    storyboard = (
        await client.put(
            f"/api/v1/projects/{project['id']}/storyboard",
            json={
                "shots": [
                    {
                        "description": "Opening",
                        "prompt_en": "Opening shot",
                        "duration_seconds": 5,
                        "aspect_ratio": "16:9",
                        "generation_mode": "text_to_video",
                    }
                ]
            },
        )
    ).json()
    return project, storyboard


@pytest.mark.api
async def test_timeline_is_created_from_storyboard_and_can_be_updated(client):
    project, storyboard = await setup_project(client)
    shot = storyboard["shots"][0]

    response = await client.get(f"/api/v1/projects/{project['id']}/timeline")
    assert response.status_code == 200
    timeline = response.json()
    assert timeline["version"] == 1
    assert timeline["spec"]["tracks"][0]["clips"][0]["source"] == {
        "type": "generated",
        "shot_id": shot["id"],
    }
    assert timeline["checksum"]

    spec = {
        "version": 1,
        "canvas": {"width": 1280, "height": 720, "fps": 30},
        "tracks": [
            {
                "id": "video-main",
                "type": "video",
                "clips": [
                    {
                        "id": "opening",
                        "start": 0,
                        "duration": 5,
                        "source": {"type": "generated", "shot_id": shot["id"]},
                    }
                ],
            },
            {
                "id": "titles",
                "type": "overlay",
                "clips": [
                    {
                        "id": "title",
                        "start": 0,
                        "duration": 3,
                        "source": {"type": "text", "text": "AI Breakfast"},
                    }
                ],
            },
        ],
    }
    updated = await client.put(
        f"/api/v1/projects/{project['id']}/timeline",
        json={"spec": spec, "expected_version": 1},
    )
    assert updated.status_code == 200
    body = updated.json()
    assert body["version"] == 2
    assert len(body["spec"]["tracks"]) == 2
    assert body["checksum"] != timeline["checksum"]

    stale = await client.put(
        f"/api/v1/projects/{project['id']}/timeline",
        json={"spec": spec, "expected_version": 1},
    )
    assert stale.status_code == 409


@pytest.mark.api
async def test_timeline_rejects_shot_outside_project(client):
    project, _ = await setup_project(client)
    spec = {
        "version": 1,
        "tracks": [
            {
                "id": "video-main",
                "type": "video",
                "clips": [
                    {
                        "id": "outside",
                        "start": 0,
                        "duration": 3,
                        "source": {
                            "type": "generated",
                            "shot_id": "00000000-0000-0000-0000-000000000001",
                        },
                    }
                ],
            }
        ],
    }
    response = await client.put(
        f"/api/v1/projects/{project['id']}/timeline",
        json={"spec": spec},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "TIMELINE_SHOT_NOT_FOUND"


@pytest.mark.api
async def test_timeline_renders_text_cards_to_an_export_asset(client):
    project, _ = await setup_project(client)
    spec = {
        "version": 1,
        "canvas": {"width": 640, "height": 360, "fps": 24},
        "tracks": [
            {
                "id": "video-main",
                "type": "video",
                "clips": [
                    {
                        "id": "title-card",
                        "start": 0,
                        "duration": 1,
                        "source": {"type": "text", "text": "AI Breakfast"},
                    }
                ],
            }
        ],
    }
    updated = await client.put(
        f"/api/v1/projects/{project['id']}/timeline",
        json={"spec": spec},
    )
    assert updated.status_code == 200
    rendered = await client.post(f"/api/v1/projects/{project['id']}/timeline/render")
    assert rendered.status_code == 201
    payload = rendered.json()
    assert payload["filename"].endswith("-timeline.mp4")
    content = await client.get(payload["content_url"])
    assert content.status_code == 200
    assert content.headers["content-type"].startswith("video/mp4")
    assert len(content.content) > 1000
