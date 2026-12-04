import pytest

from tests.conftest import register


async def create_project(client) -> dict:
    response = await client.post(
        "/api/v1/projects",
        json={"title": "Chloe demo", "brief": "A short character-led film"},
    )
    assert response.status_code == 201
    return response.json()


@pytest.mark.api
async def test_internal_character_is_available(client):
    assert (await register(client)).status_code == 201
    response = await client.get("/api/v1/internal-characters")
    assert response.status_code == 200
    items = response.json()
    assert items[0]["id"] == "chloe-lin"
    assert items[0]["name"] == "Chloe Lin"


@pytest.mark.api
async def test_chloe_can_be_added_without_uploading_files(client):
    assert (await register(client)).status_code == 201
    project = await create_project(client)

    response = await client.post(
        f"/api/v1/projects/{project['id']}/characters/from-template"
    )
    assert response.status_code == 201
    body = response.json()
    assert body["character"]["name"] == "Chloe Lin"
    assert body["character"]["index"] == 0
    assert len(body["storyboard"]["characters"]) == 1
    assert len(body["assets"]) == 3
    character_id = body["character"]["id"]
    assert all(
        asset["filename"].startswith(f"character-{character_id}-")
        for asset in body["assets"]
    )

    events = await client.get(f"/api/v1/projects/{project['id']}/events")
    assert [item["type"] for item in events.json()["items"]] == [
        "project.created",
        "storyboard.replaced",
    ]


@pytest.mark.api
async def test_chloe_reference_is_automatically_sent_for_a_mentioned_shot(client):
    assert (await register(client)).status_code == 201
    project = (
        await client.post(
            "/api/v1/projects",
            json={"title": "Chloe reference", "brief": "A character film"},
        )
    ).json()
    applied = (
        await client.post(f"/api/v1/projects/{project['id']}/characters/from-template")
    ).json()
    wide_asset = next(
        asset for asset in applied["assets"] if "chloe-100" in asset["filename"]
    )
    storyboard = await client.put(
        f"/api/v1/projects/{project['id']}/storyboard",
        json={
            "characters": [
                {
                    "name": "Chloe Lin",
                    "description": "Chloe Lin",
                    "prompt_en": "Chloe Lin",
                }
            ],
            "shots": [
                {
                    "description": "Chloe walks through a wide city alley",
                    "prompt_en": "Chloe Lin walks through a wide city alley, full body",
                    "duration_seconds": 5,
                    "aspect_ratio": "16:9",
                    "generation_mode": "image_to_video",
                }
            ],
        },
    )
    assert storyboard.status_code == 200
    build = (await client.post(f"/api/v1/projects/{project['id']}/builds")).json()
    executed = await client.post(
        f"/api/v1/projects/{project['id']}/builds/{build['id']}/execute",
        json={"approved": True},
    )
    assert executed.status_code == 200
    references = executed.json()["manifest"]["artifacts"][0]["reference_checksums"]
    assert wide_asset["checksum"] in references



@pytest.mark.unit
def test_default_reference_percentage_is_half_body():
    from videoagent.services.project_builds import _reference_percentage

    assert _reference_percentage("A cinematic shot of Chloe") == 50
    assert _reference_percentage("Close-up portrait of Chloe") == 50
    assert _reference_percentage("Medium shot of Chloe") == 75
    assert _reference_percentage("Full body walking shot of Chloe") == 100
