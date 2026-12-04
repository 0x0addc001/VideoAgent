#!/usr/bin/env python3
"""Build the Chloe Lin demo project end to end and export demo-page files.

Usage (from the repository root, with a provider login already configured):

    uv run --project services/api python scripts/build_chloe_demo.py
    uv run --project services/api python scripts/build_chloe_demo.py --provider mock

The script creates a temporary SQLite project, applies the built-in Chloe Lin
character, submits six shots, composes a final cut with FFmpeg, and writes the
static demo snapshot/assets used by the GitHub Pages demo.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

import httpx

REPO_ROOT = Path(__file__).resolve().parent.parent
API_ROOT = REPO_ROOT / "services" / "api"
sys.path.insert(0, str(API_ROOT / "src"))

from videoagent.config import Settings  # noqa: E402
from videoagent.main import create_app  # noqa: E402

SHOTS = [
    {
        "name": "The blank page",
        "description": "Chloe sits at a table in the blue studio and opens a blank notebook.",
        "prompt_en": (
            "Cinematic medium shot, Chloe Lin seated at a small wooden table in a blue "
            "seamless studio with a concrete floor, opening a blank notebook, soft window "
            "light from camera left, calm curious expression, gray fitted t-shirt and blue "
            "jeans, natural skin texture, restrained handheld camera, 16:9."
        ),
        "duration_seconds": 5,
    },
    {
        "name": "Three words",
        "description": "Close-up of a hand writing MORNING, CITY, QUIET in a notebook.",
        "prompt_en": (
            "Extreme close-up of a hand writing three words on textured paper in a notebook: "
            "MORNING, CITY, QUIET, black ink, soft morning light, shallow depth of field, "
            "cinematic macro photography, 16:9."
        ),
        "duration_seconds": 4,
        "generation_mode": "text_to_video",
    },
    {
        "name": "The city answers",
        "description": "Chloe walks through a narrow city alley, trailing one hand on the wall.",
        "prompt_en": (
            "Cinematic tracking shot, Chloe Lin walking slowly through a narrow city alley at "
            "early morning, gray fitted t-shirt, blue jeans, gray canvas sneakers, one hand "
            "lightly trailing the brick wall, soft golden sunlight across her face, gentle "
            "handheld movement, consistent identity, 16:9."
        ),
        "duration_seconds": 8,
    },
    {
        "name": "Listening",
        "description": "Chloe stands at an empty crosswalk holding a small field recorder.",
        "prompt_en": (
            "Cinematic medium shot, Chloe Lin standing at an empty city crosswalk in the "
            "morning, holding a small portable audio recorder, eyes closed, listening, gray "
            "t-shirt and blue jeans, soft overcast light, distant buildings, quiet urban "
            "atmosphere, 16:9."
        ),
        "duration_seconds": 7,
    },
    {
        "name": "The city writes back",
        "description": "Chloe stands on a rooftop, looking at the skyline as wind moves her hair.",
        "prompt_en": (
            "Cinematic wide shot, Chloe Lin on a city rooftop in the early morning, gray "
            "t-shirt and blue jeans, wind moving loose strands of hair, looking out at a soft "
            "hazy skyline, quiet expression turning into a faint smile, film grain, slow "
            "push-in, consistent identity, 16:9."
        ),
        "duration_seconds": 8,
    },
    {
        "name": "Field Notes",
        "description": "Chloe closes the notebook in the studio and looks into the camera.",
        "prompt_en": (
            "Cinematic medium close-up, Chloe Lin back in the blue studio, closing a notebook, "
            "looking directly into the camera with a calm confident expression, gray fitted "
            "t-shirt, blue jeans, soft studio light, very slow push-in, 16:9."
        ),
        "duration_seconds": 6,
    },
]


def run(command: list[str]) -> None:
    subprocess.run(command, check=True, capture_output=True)


async def build(provider: str) -> dict:
    work = Path(tempfile.mkdtemp(prefix="chloe-demo-"))
    Settings.model_config["env_file"] = str(API_ROOT / ".env")
    settings = Settings(
        database_url=f"sqlite+aiosqlite:///{work / 'demo.db'}",
        media_dir=str(work / "media"),
        video_provider=provider,
        celery_enabled=False,
        starting_user_credits=1000,
        llm_api_key=None,
        llm_model=None,
        admin_emails=[],
    )
    app = create_app(settings)
    async with app.router.lifespan_context(app):  # noqa: SIM117
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://demo"
        ) as client:
            await client.post(
                "/api/v1/auth/register",
                json={
                    "email": f"chloe-{uuid4().hex[:8]}@example.com",
                    "password": "Chloe-Demo-2026",
                },
            )
            project = (
                await client.post(
                    "/api/v1/projects",
                    json={
                        "title": "Chloe Lin — Field Notes 01",
                        "brief": (
                            "A 40-second cinematic portrait of creative director Chloe Lin. "
                            "She begins with a blank page in a blue studio, writes three words, "
                            "and steps into the city as it answers her. Quiet, observational, "
                            "warm, restrained camera, consistent character identity."
                        ),
                    },
                )
            ).json()
            applied = (
                await client.post(f"/api/v1/projects/{project['id']}/characters/from-template")
            ).json()
            storyboard = await client.put(
                f"/api/v1/projects/{project['id']}/storyboard",
                json={
                    "scenes": [
                        {
                            "name": "Blue studio",
                            "description": "A calm blue seamless studio with a wooden table and concrete floor.",
                            "location": "Studio",
                            "prompt_en": "Blue seamless studio, wooden table, concrete floor, soft window light.",
                        },
                        {
                            "name": "City alley",
                            "description": "A narrow brick alley with early morning light and worn walls.",
                            "location": "City alley",
                            "prompt_en": "Narrow brick alley, early morning light, worn walls, quiet city.",
                        },
                        {
                            "name": "Rooftop",
                            "description": "A rooftop above a hazy city skyline at sunrise.",
                            "location": "Rooftop",
                            "prompt_en": "City rooftop, hazy sunrise skyline, soft wind, cinematic.",
                        },
                    ],
                    "shots": [
                        {
                            **shot,
                            "aspect_ratio": "16:9",
                            "generation_mode": shot.get("generation_mode", "image_to_video"),
                        }
                        for shot in SHOTS
                    ]
                },
            )
            storyboard.raise_for_status()
            build_response = await client.post(f"/api/v1/projects/{project['id']}/builds")
            build_response.raise_for_status()
            build_data = build_response.json()
            executed = await client.post(
                f"/api/v1/projects/{project['id']}/builds/{build_data['id']}/execute",
                json={"approved": True},
            )
            executed.raise_for_status()
            return {
                "work": str(work),
                "project": project,
                "character": applied["character"],
                "assets": applied["assets"],
                "storyboard": storyboard.json(),
                "build": executed.json(),
            }


def compose(work: Path, build_data: dict) -> Path:
    media = work / "media"
    artifacts = build_data["manifest"]["artifacts"]
    files = [media / item["storage_key"] for item in artifacts]
    if not all(path.is_file() for path in files):
        raise RuntimeError("A build artifact is missing")
    listing = work / "concat.txt"
    listing.write_text(
        "".join(f"file '{path}'\n" for path in files),
        encoding="utf-8",
    )
    final = work / "final-cut.mp4"
    run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(listing),
            "-vf",
            "delogo=x=20:y=8:w=150:h=55",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(final),
        ]
    )
    return final


def export_demo(data: dict, final_cut: Path) -> None:
    work = Path(data["work"])
    demo = REPO_ROOT / "docs" / "demo"
    media = demo / "media"
    media.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(final_cut, demo / "final-cut.mp4")

    character = data["character"]
    character_asset = data["assets"][0]
    shot_assets = []
    for item in data["build"]["manifest"]["artifacts"]:
        shot_assets.append(
            {
                "id": item["artifact_id"],
                "kind": "generated",
                "content_type": "video/mp4",
                "filename": f"shot-{item['shot_id']}.mp4",
                "shot_id": item["shot_id"],
                "thumb": f"media/{item['artifact_id']}.jpg",
            }
        )
        run(
            [
                "ffmpeg",
                "-y",
                "-ss",
                "1",
                "-i",
                str(work / "media" / item["storage_key"]),
                "-frames:v",
                "1",
                str(media / f"{item['artifact_id']}.jpg"),
            ]
        )
    shutil.copyfile(
        REPO_ROOT
        / "apps"
        / "web"
        / "public"
        / "media"
        / "characters"
        / "chloe-lin"
        / "chloe-100.jpg",
        media / f"{character_asset['id']}.jpg",
    )
    snapshot = {
        "project": {
            "title": data["project"]["title"],
            "brief": data["project"]["brief"],
        },
        "storyboard": {
            "id": data["storyboard"]["id"],
            "project_id": data["project"]["id"],
            "version": data["storyboard"]["version"],
            "shots": data["storyboard"]["shots"],
            "characters": data["storyboard"]["characters"],
            "scenes": data["storyboard"]["scenes"],
            "created_at": data["storyboard"]["created_at"],
            "updated_at": data["storyboard"]["updated_at"],
        },
        "assets": [
            {
                "id": character_asset["id"],
                "kind": "generated",
                "content_type": "image/jpeg",
                "filename": f"character-{character['id']}-chloe-100.jpg",
                "shot_id": None,
                "thumb": f"media/{character_asset['id']}.jpg",
            },
            *shot_assets,
            {
                "id": "demo-final-cut",
                "kind": "export",
                "content_type": "video/mp4",
                "filename": "chloe-field-notes-01.mp4",
                "shot_id": None,
                "thumb": f"media/{shot_assets[0]['id']}.jpg",
            },
            {
                "id": "demo-cover",
                "kind": "cover",
                "content_type": "image/jpeg",
                "filename": "chloe-field-notes-cover.jpg",
                "shot_id": None,
                "thumb": f"media/{shot_assets[0]['id']}.jpg",
            },
        ],
        "versions": [
            {
                "revision": 1,
                "label": "Chloe Lin demo",
                "created_at": data["storyboard"]["created_at"],
            }
        ],
    }
    snapshot_text = json.dumps(snapshot, indent=2, ensure_ascii=False)
    (REPO_ROOT / "apps" / "web" / "src" / "demo" / "snapshot.json").write_text(
        snapshot_text,
        encoding="utf-8",
    )
    (demo / "snapshot.json").write_text(snapshot_text, encoding="utf-8")
    public_demo = REPO_ROOT / "apps" / "web" / "public" / "demo"
    if public_demo.parent.is_dir():
        shutil.copytree(demo, public_demo, dirs_exist_ok=True)
    (demo / "chloe-build.json").write_text(
        json.dumps(data["build"], indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--provider", default="pippit")
    args = parser.parse_args()
    data = await build(args.provider)
    final_cut = compose(Path(data["work"]), data["build"])
    export_demo(data, final_cut)
    print(f"demo built: {final_cut}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
