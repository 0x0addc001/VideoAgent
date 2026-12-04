import pytest

from tests.conftest import register


@pytest.mark.api
async def test_music_library_can_be_added_to_a_project(client):
    assert (await register(client)).status_code == 201
    project = (
        await client.post(
            "/api/v1/projects",
            json={"title": "Music project", "brief": "A quiet character film"},
        )
    ).json()

    library = await client.get("/api/v1/music-library")
    assert library.status_code == 200
    tracks = library.json()
    assert {track["id"] for track in tracks} == {"beautiful-dream", "long-road"}

    added = await client.post(
        f"/api/v1/projects/{project['id']}/music-library/beautiful-dream"
    )
    assert added.status_code == 201
    asset = added.json()
    assert asset["kind"] == "music"
    assert asset["content_type"] == "audio/mpeg"
    assert asset["filename"] == "Beautiful Dream.mp3"

    content = await client.get(asset["content_url"])
    assert content.status_code == 200
    assert content.headers["content-type"].startswith("audio/mpeg")
    assert len(content.content) > 1_000_000

    duplicate = await client.post(
        f"/api/v1/projects/{project['id']}/music-library/beautiful-dream"
    )
    assert duplicate.status_code == 201
    assert duplicate.json()["id"] == asset["id"]
