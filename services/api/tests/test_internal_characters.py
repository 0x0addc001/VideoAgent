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
