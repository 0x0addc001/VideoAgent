from uuid import UUID

import pytest
from sqlalchemy import delete

from tests.conftest import register
from videoagent.models import ProjectEvent
from videoagent.services.project_events import (
    backfill_project_events,
    fold_project_events,
    list_project_events,
    project_projection,
)


async def create_project(client) -> dict:
    response = await client.post(
        "/api/v1/projects",
        json={"title": "Event sourced film", "brief": "A short product film"},
    )
    assert response.status_code == 201
    return response.json()


async def add_storyboard(client, project_id: str) -> dict:
    response = await client.put(
        f"/api/v1/projects/{project_id}/storyboard",
        json={
            "characters": [
                {
                    "name": "Avery",
                    "description": "The recurring lead.",
                    "prompt_en": "Cinematic portrait of Avery",
                }
            ],
            "shots": [
                {
                    "description": "The product emerges from shadow.",
                    "prompt_en": "Cinematic product reveal",
                    "duration_seconds": 5,
                    "aspect_ratio": "16:9",
                    "generation_mode": "text_to_video",
                }
            ],
        },
    )
    assert response.status_code == 200
    return response.json()


@pytest.mark.api
async def test_project_creation_appends_an_event_and_projects_state(client):
    assert (await register(client)).status_code == 201
    project = await create_project(client)

    events = await client.get(f"/api/v1/projects/{project['id']}/events")
    assert events.status_code == 200
    body = events.json()
    assert body["next_after"] == 1
    assert [item["type"] for item in body["items"]] == ["project.created"]
    assert body["items"][0]["actor_type"] == "user"

    state = await client.get(f"/api/v1/projects/{project['id']}/state")
    assert state.status_code == 200
    projected = state.json()
    assert projected["last_seq"] == 1
    assert projected["project"]["title"] == "Event sourced film"
    assert projected["storyboard"] is None


@pytest.mark.api
async def test_storyboard_write_is_replayable_from_events(client):
    assert (await register(client)).status_code == 201
    project = await create_project(client)
    storyboard = await add_storyboard(client, project["id"])

    events = await client.get(f"/api/v1/projects/{project['id']}/events")
    body = events.json()
    assert [item["type"] for item in body["items"]] == [
        "project.created",
        "storyboard.replaced",
    ]
    assert body["next_after"] == 2

    state = await client.get(f"/api/v1/projects/{project['id']}/state")
    projected = state.json()
    assert projected["last_seq"] == 2
    assert projected["storyboard"]["version"] == storyboard["version"]
    assert projected["storyboard"]["shots"][0]["prompt_en"] == "Cinematic product reveal"


@pytest.mark.api
async def test_snapshot_plus_tail_matches_full_replay(client, app):
    assert (await register(client)).status_code == 201
    project = await create_project(client)
    storyboard = await add_storyboard(client, project["id"])
    shot_id = storyboard["shots"][0]["id"]

    snapshot = await client.post(f"/api/v1/projects/{project['id']}/snapshots")
    assert snapshot.status_code == 201
    assert snapshot.json()["seq"] == 2

    updated = await client.patch(
        f"/api/v1/projects/{project['id']}/storyboard/shots/{shot_id}",
        json={"prompt_en": "Cinematic product reveal, revised"},
    )
    assert updated.status_code == 200

    async with app.state.database.session() as session:
        project_id = UUID(project["id"])
        events = await list_project_events(session, project_id=project_id, limit=500)
        full = fold_project_events(events)
        projected, last_seq = await project_projection(session, project_id=project_id)

    assert last_seq == 3
    assert projected == full
    assert projected["storyboard"]["shots"][0]["prompt_en"] == "Cinematic product reveal, revised"


@pytest.mark.api
async def test_snapshot_list_exposes_saved_checkpoint(client):
    assert (await register(client)).status_code == 201
    project = await create_project(client)
    await add_storyboard(client, project["id"])
    assert (await client.post(f"/api/v1/projects/{project['id']}/snapshots")).status_code == 201

    snapshots = await client.get(f"/api/v1/projects/{project['id']}/snapshots")
    assert snapshots.status_code == 200
    items = snapshots.json()["items"]
    assert len(items) == 1
    assert items[0]["seq"] == 2



@pytest.mark.api
async def test_stale_if_match_returns_conflict_and_fresh_match_succeeds(client):
    assert (await register(client)).status_code == 201
    project = await create_project(client)
    await add_storyboard(client, project["id"])

    fetched = await client.get(f"/api/v1/projects/{project['id']}/storyboard")
    assert fetched.headers["etag"] == '"v1"'

    stale = await client.put(
        f"/api/v1/projects/{project['id']}/storyboard",
        headers={"If-Match": '"v0"'},
        json={"shots": []},
    )
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "STORYBOARD_VERSION_CONFLICT"

    fresh = await client.put(
        f"/api/v1/projects/{project['id']}/storyboard",
        headers={"If-Match": '"v1"'},
        json={"shots": []},
    )
    assert fresh.status_code == 200
    assert fresh.headers["etag"] == '"v2"'


@pytest.mark.api
async def test_backfill_creates_initial_events_for_legacy_project(client, app):
    assert (await register(client)).status_code == 201
    project = await create_project(client)
    await add_storyboard(client, project["id"])
    project_id = UUID(project["id"])

    async with app.state.database.session() as session:
        await session.execute(delete(ProjectEvent).where(ProjectEvent.project_id == project_id))
        await session.commit()
        created = await backfill_project_events(session, project_id)
        await session.commit()

    assert created == 2
    events = await client.get(f"/api/v1/projects/{project['id']}/events")
    assert [item["type"] for item in events.json()["items"]] == [
        "project.created",
        "storyboard.replaced",
    ]



@pytest.mark.api
async def test_shot_patch_advances_storyboard_etag_and_rejects_stale_writer(client):
    assert (await register(client)).status_code == 201
    project = await create_project(client)
    storyboard = await add_storyboard(client, project["id"])
    shot_id = storyboard["shots"][0]["id"]

    updated = await client.patch(
        f"/api/v1/projects/{project['id']}/storyboard/shots/{shot_id}",
        headers={"If-Match": '"v1"'},
        json={"prompt_en": "Revised prompt"},
    )
    assert updated.status_code == 200
    assert updated.headers["etag"] == '"v2"'

    stale = await client.patch(
        f"/api/v1/projects/{project['id']}/storyboard/shots/{shot_id}",
        headers={"If-Match": '"v1"'},
        json={"prompt_en": "Conflicting prompt"},
    )
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "STORYBOARD_VERSION_CONFLICT"



@pytest.mark.api
async def test_different_shots_can_be_edited_without_false_conflicts(client):
    assert (await register(client)).status_code == 201
    project = await create_project(client)
    response = await client.put(
        f"/api/v1/projects/{project['id']}/storyboard",
        json={
            "shots": [
                {
                    "description": "First",
                    "prompt_en": "First shot",
                    "duration_seconds": 5,
                    "aspect_ratio": "16:9",
                    "generation_mode": "text_to_video",
                },
                {
                    "description": "Second",
                    "prompt_en": "Second shot",
                    "duration_seconds": 5,
                    "aspect_ratio": "16:9",
                    "generation_mode": "text_to_video",
                },
            ]
        },
    )
    assert response.status_code == 200
    shots = response.json()["shots"]

    first = await client.patch(
        f"/api/v1/projects/{project['id']}/storyboard/shots/{shots[0]['id']}",
        headers={"If-Match": "s1"},
        json={"prompt_en": "First revised"},
    )
    assert first.status_code == 200
    assert first.json()["revision"] == 2

    second = await client.patch(
        f"/api/v1/projects/{project['id']}/storyboard/shots/{shots[1]['id']}",
        headers={"If-Match": "s1"},
        json={"prompt_en": "Second revised"},
    )
    assert second.status_code == 200
    assert second.json()["revision"] == 2

    stale = await client.patch(
        f"/api/v1/projects/{project['id']}/storyboard/shots/{shots[0]['id']}",
        headers={"If-Match": "s1"},
        json={"prompt_en": "Stale overwrite"},
    )
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "STORYBOARD_ENTITY_CONFLICT"
