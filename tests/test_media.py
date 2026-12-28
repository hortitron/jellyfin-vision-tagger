import subprocess

import pytest
from PIL import Image

from jellyfin_vision_tagger.config import FrameSettings
from jellyfin_vision_tagger.media import (
    MediaError,
    SceneChange,
    extract_frames,
    find_scene_changes,
    place_frames,
    read_info,
    save_frame,
    spread_times,
)


def test_reads_length_date_and_sound(sample_video):
    info = read_info(sample_video)

    assert info.duration == pytest.approx(3, abs=0.2)
    assert info.recorded_on == "2024-07-15"
    assert info.has_audio


def test_date_of_a_conversion_is_not_the_recording_date(sample_video, tmp_path):
    converted = tmp_path / "Sea.mkv"
    date = "creation_time=2025-02-09T05:19:14Z"
    command = ["ffmpeg", "-v", "error", "-i", str(sample_video), "-c", "copy", "-metadata", date, str(converted)]
    subprocess.run(command, check=True)

    assert read_info(converted).recorded_on == ""


def test_broken_file_is_an_error(tmp_path):
    broken = tmp_path / "broken.mp4"
    broken.write_bytes(b"not a video")

    with pytest.raises(MediaError):
        read_info(broken)


def test_even_times_skip_nothing():
    assert spread_times(0, 100, 4, []) == [12.5, 37.5, 62.5, 87.5]


def test_strongest_scene_change_wins_in_its_part():
    changes = [SceneChange(10, 0.3), SceneChange(20, 0.9), SceneChange(30, 0.4)]

    assert spread_times(0, 100, 2, changes) == [20, 75]


def test_finds_scene_change(sample_video):
    times = [change.time for change in find_scene_changes(sample_video)]

    assert any(time == pytest.approx(1, abs=0.3) for time in times)


@pytest.mark.parametrize("method", ["uniform", "scenes"])
def test_takes_asked_number_of_frames(sample_video, tmp_path, method):
    settings = FrameSettings(count=5, method=method, width=160)

    frames = extract_frames(sample_video, read_info(sample_video), settings, tmp_path)

    assert len(frames) == 5
    assert frames == sorted(frames, key=lambda frame: frame.time)


def test_dense_start_takes_a_third_of_frames_from_the_first_quarter():
    times = place_frames(0, 100, 12, True, [])

    assert len(times) == 12
    assert len([time for time in times if time < 25]) == 4
    assert times == sorted(times)
    assert place_frames(0, 100, 4, True, []) == [12.5, 37.5, 62.5, 87.5]


def test_old_recording_with_long_pixels_is_not_squashed(tmp_path):
    """A widescreen picture stored as 704x576, as on a DVD."""
    video = tmp_path / "old.mp4"
    command = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=704x576:d=1", "-vf", "setsar=16/11", str(video)]
    subprocess.run(command, check=True)

    assert save_frame(video, 0.5, 1280, tmp_path / "frame.jpg")

    with Image.open(tmp_path / "frame.jpg") as image:
        assert image.width / image.height == pytest.approx(16 / 9, abs=0.01)
