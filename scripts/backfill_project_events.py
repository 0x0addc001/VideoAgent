#!/usr/bin/env python3
"""Backfill event streams for projects created before Phase 1.

Usage (from the repository root):

    uv run --project services/api python scripts/backfill_project_events.py
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

from sqlalchemy import select

REPO_ROOT = Path(__file__).resolve().parent.parent
API_ROOT = REPO_ROOT / "services" / "api"
sys.path.insert(0, str(API_ROOT / "src"))

from videoagent.config import get_settings  # noqa: E402
from videoagent.db import Database  # noqa: E402
from videoagent.models import Project  # noqa: E402
from videoagent.services.project_events import backfill_project_events  # noqa: E402


async def main() -> int:
    database = Database(get_settings())
    await database.create_schema()
    total = 0
    try:
        async with database.session() as session:
            projects = list(await session.scalars(select(Project).order_by(Project.created_at)))
            for project in projects:
                created = await backfill_project_events(session, project.id)
                total += created
                if created:
                    print(f"backfilled {project.id}: {created} events")
            await session.commit()
    finally:
        await database.dispose()
    print(f"done: {total} events")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
