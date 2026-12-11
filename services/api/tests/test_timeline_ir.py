from uuid import uuid4

import pytest

from videoagent.services.timeline_ir import (
    AssetSource,
    Canvas,
    Clip,
    GeneratedSource,
    TextSource,
    TimelineSpec,
    Track,
    legacy_timeline_from_shots,
)


def test_timeline_checksum_is_deterministic_and_content_sensitive():
    shot_id = uuid4()
    timeline = TimelineSpec(
        canvas=Canvas(width=1280, height=720),
        tracks=[
            Track(
                id="video",
                type="video",
                clips=[
                    Clip(
                        id="clip-1",
                        start=0,
                        duration=5,
                        source=GeneratedSource(shot_id=shot_id),
                    )
                ],
            )
        ],
    )
    same = TimelineSpec.model_validate(timeline.model_dump())
    assert timeline.checksum() == same.checksum()
    changed = timeline.model_copy(deep=True)
    changed.tracks[0].clips[0].duration = 6
    assert timeline.checksum() != changed.checksum()


def test_timeline_rejects_duplicate_ids_and_invalid_trim():
    shot_id = uuid4()
    with pytest.raises(ValueError, match="duplicated"):
        TimelineSpec(
            tracks=[
                Track(
                    id="video",
                    type="video",
                    clips=[
                        Clip(
                            id="same",
                            start=0,
                            duration=1,
                            source=GeneratedSource(shot_id=shot_id),
                        ),
                        Clip(
                            id="same",
                            start=1,
                            duration=1,
                            source=GeneratedSource(shot_id=shot_id),
                        ),
                    ],
                )
            ]
        )
    with pytest.raises(ValueError, match="trim range"):
        TimelineSpec(
            tracks=[
                Track(
                    id="video",
                    type="video",
                    clips=[
                        Clip(
                            id="clip",
                            start=0,
                            duration=1,
                            source=AssetSource(
                                asset_id=uuid4(),
                                in_seconds=3,
                                out_seconds=2,
                            ),
                        )
                    ],
                )
            ]
        )


def test_legacy_storyboard_adapts_to_timeline():
    shot_id = uuid4()
    timeline = legacy_timeline_from_shots(
        [
            {"id": str(shot_id), "duration_seconds": 4},
            {"id": str(uuid4()), "duration_seconds": 6},
        ],
        canvas=Canvas(width=1280, height=720),
    )
    assert timeline.canvas.width == 1280
    assert len(timeline.tracks) == 1
    assert [clip.start for clip in timeline.tracks[0].clips] == [0, 4]
    assert timeline.tracks[0].clips[0].source.type == "generated"
    assert timeline.tracks[0].clips[0].duration == 4


def test_text_and_asset_clips_are_supported():
    clip = Clip(
        id="title",
        start=0,
        duration=3,
        source=TextSource(text="AI Breakfast"),
    )
    assert clip.source.type == "text"
    assert clip.transform.opacity == 1
