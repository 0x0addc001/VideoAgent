#!/usr/bin/env python3
"""Add entity revision columns to an existing SQLite database.

Usage (from the repository root):

    uv run --project services/api python scripts/migrate_entity_revisions.py
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
API_ROOT = REPO_ROOT / "services" / "api"
DEFAULT_DATABASE_URL = "sqlite+aiosqlite:///./.data/videoagent.db"


def read_database_url() -> str:
    env_file = API_ROOT / ".env"
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped.startswith("VIDEOAGENT_DATABASE_URL="):
                return stripped.split("=", 1)[1].strip().strip('"').strip("'")
    return DEFAULT_DATABASE_URL


def sqlite_path(database_url: str) -> Path:
    if not database_url.startswith("sqlite"):
        raise SystemExit(
            "This helper only migrates SQLite. Use a PostgreSQL migration in production."
        )
    raw = database_url.removeprefix("sqlite+aiosqlite:///").removeprefix("sqlite:///")
    path = Path(raw).expanduser()
    return path if path.is_absolute() else (API_ROOT / path).resolve()


def main() -> int:
    path = sqlite_path(read_database_url())
    if not path.exists():
        raise SystemExit(f"Database not found: {path}")
    added = 0
    with sqlite3.connect(path) as connection:
        for table in ("shots", "characters", "scenes"):
            columns = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
            if "revision" not in columns:
                connection.execute(
                    f"ALTER TABLE {table} ADD COLUMN revision INTEGER NOT NULL DEFAULT 1"
                )
                added += 1
                print(f"added {table}.revision")
        artifact_table = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='build_artifacts'"
        ).fetchone()
        artifact_columns = (
            {row[1] for row in connection.execute("PRAGMA table_info(build_artifacts)")}
            if artifact_table
            else set()
        )
        for column, definition in (
            ("cache_key", "VARCHAR(64)"),
            ("provider", "VARCHAR(64)"),
            ("model", "VARCHAR(200)"),
        ):
            if artifact_table and column not in artifact_columns:
                connection.execute(
                    f"ALTER TABLE build_artifacts ADD COLUMN {column} {definition}"
                )
                added += 1
                print(f"added build_artifacts.{column}")
        connection.commit()
    print(f"done: {added} columns added")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
