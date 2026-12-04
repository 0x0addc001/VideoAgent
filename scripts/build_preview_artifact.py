#!/usr/bin/env python3
"""Package the mock E2E output into a downloadable video preview bundle."""

from __future__ import annotations

import argparse
import html
import json
import os
import shutil
from datetime import UTC, datetime
from pathlib import Path


def find_one(root: Path, pattern: str) -> Path | None:
    matches = sorted(root.rglob(pattern))
    return matches[0] if matches else None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default="test-results")
    parser.add_argument("--out", default="preview-artifact")
    args = parser.parse_args()

    root = Path(args.root)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    video = find_one(root, "delivered-video.mp4")
    poster = find_one(root, "*.png")
    if video is not None:
        shutil.copyfile(video, out / "preview.mp4")
    if poster is not None:
        shutil.copyfile(poster, out / "poster.png")

    manifest = {
        "generated_at": datetime.now(UTC).isoformat(),
        "run_id": os.environ.get("GITHUB_RUN_ID"),
        "sha": os.environ.get("GITHUB_SHA"),
        "video": "preview.mp4" if video is not None else None,
        "poster": "poster.png" if poster is not None else None,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    video_tag = (
        '<video controls preload="metadata" src="preview.mp4" poster="poster.png"></video>'
        if video is not None
        else "<p>No MP4 was produced by this run. Check the E2E report in the workflow artifacts.</p>"
    )
    (out / "index.html").write_text(
        f"""<!doctype html>
<html lang="en">
<meta charset="utf-8">
<title>VideoAgent preview</title>
<style>
body {{ font-family: system-ui, sans-serif; max-width: 960px; margin: 40px auto; padding: 0 20px; background: #f7f4e9; color: #1c1a16; }}
video {{ width: 100%; border-radius: 12px; background: #111; }}
code {{ background: #e8e2d3; padding: 2px 6px; border-radius: 4px; }}
</style>
<h1>VideoAgent preview</h1>
<p>Mock-provider E2E output. This bundle is an artifact, not a deployed environment.</p>
{video_tag}
<p>Run <code>{html.escape(str(manifest["run_id"]))}</code> · commit <code>{html.escape(str(manifest["sha"]))}</code></p>
</html>""",
        encoding="utf-8",
    )
    print(f"preview bundle: {out} (video={video is not None}, poster={poster is not None})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
