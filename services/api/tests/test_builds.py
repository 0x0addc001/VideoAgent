import pytest

from tests.conftest import register


async def setup_project(client) -> dict:
    assert (await register(client)).status_code == 201
    project = (
        await client.post(
            "/api/v1/projects",
            json={"title": "Build manifest film", "brief": "A short film"},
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
                    },
                    {
                        "description": "Close",
                        "prompt_en": "Closing shot",
                        "duration_seconds": 3,
                        "aspect_ratio": "9:16",
                        "generation_mode": "text_to_video",
                    },
                ]
            },
        )
    ).json()
    return {"project": project, "storyboard": storyboard}


@pytest.mark.api
async def test_build_manifest_captures_project_seq_and_shot_cache_keys(client):
    data = await setup_project(client)
    project = data["project"]

    created = await client.post(f"/api/v1/projects/{project['id']}/builds")
    assert created.status_code == 201
    build = created.json()
    assert build["status"] == "planned"
    assert build["project_seq"] == 2
    assert build["storyboard_version"] == 1
    assert [shot["index"] for shot in build["manifest"]["shots"]] == [0, 1]
    keys = [shot["cache_key"] for shot in build["manifest"]["shots"]]
    assert len(set(keys)) == 2

    listed = await client.get(f"/api/v1/projects/{project['id']}/builds")
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()["items"]] == [build["id"]]

    fetched = await client.get(f"/api/v1/projects/{project['id']}/builds/{build['id']}")
    assert fetched.status_code == 200
    assert fetched.json()["manifest"] == build["manifest"]


@pytest.mark.api
async def test_build_cache_key_changes_after_shot_edit(client):
    data = await setup_project(client)
    project = data["project"]
    shot_id = data["storyboard"]["shots"][0]["id"]

    before = (await client.post(f"/api/v1/projects/{project['id']}/builds")).json()
    await client.patch(
        f"/api/v1/projects/{project['id']}/storyboard/shots/{shot_id}",
        json={"prompt_en": "Opening shot, revised"},
    )
    after = (await client.post(f"/api/v1/projects/{project['id']}/builds")).json()

    before_key = before["manifest"]["shots"][0]["cache_key"]
    after_key = after["manifest"]["shots"][0]["cache_key"]
    assert before_key != after_key
    assert before["manifest"]["shots"][1]["cache_key"] == after["manifest"]["shots"][1]["cache_key"]



@pytest.mark.api
async def test_planned_build_executes_into_artifacts(client):
    data = await setup_project(client)
    project = data["project"]
    build = (await client.post(f"/api/v1/projects/{project['id']}/builds")).json()

    executed = await client.post(
        f"/api/v1/projects/{project['id']}/builds/{build['id']}/execute",
        json={"approved": True},
    )
    assert executed.status_code == 200
    body = executed.json()
    assert body["status"] == "succeeded"
    assert len(body["manifest"]["artifacts"]) == 2
    assert all(item["checksum"] for item in body["manifest"]["artifacts"])



@pytest.mark.api
async def test_build_artifact_can_be_downloaded(client):
    data = await setup_project(client)
    project = data["project"]
    build = (await client.post(f"/api/v1/projects/{project['id']}/builds")).json()
    executed = (
        await client.post(
            f"/api/v1/projects/{project['id']}/builds/{build['id']}/execute",
            json={"approved": True},
        )
    ).json()
    artifact_id = executed["manifest"]["artifacts"][0]["artifact_id"]

    response = await client.get(
        f"/api/v1/projects/{project['id']}/builds/{build['id']}/artifacts/{artifact_id}"
    )
    assert response.status_code == 200
    assert response.headers["content-type"] == "video/mp4"
    assert len(response.content) > 0



@pytest.mark.api
async def test_build_execution_requires_explicit_approval(client):
    data = await setup_project(client)
    project = data["project"]
    build = (await client.post(f"/api/v1/projects/{project['id']}/builds")).json()

    response = await client.post(
        f"/api/v1/projects/{project['id']}/builds/{build['id']}/execute",
        json={"approved": False},
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "BUILD_APPROVAL_REQUIRED"


@pytest.mark.api
async def test_build_preview_lists_shots_and_artifacts(client):
    data = await setup_project(client)
    project = data["project"]
    build = (await client.post(f"/api/v1/projects/{project['id']}/builds")).json()
    await client.post(
        f"/api/v1/projects/{project['id']}/builds/{build['id']}/execute",
        json={"approved": True},
    )

    response = await client.get(
        f"/api/v1/projects/{project['id']}/builds/{build['id']}/preview"
    )
    assert response.status_code == 200
    assert "Build preview" in response.text
    assert "Download MP4" in response.text
    assert response.text.count("Download MP4") == 2
