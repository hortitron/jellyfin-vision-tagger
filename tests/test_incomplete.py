"""Videos that are still being downloaded are left alone."""

import os

import pytest

from jellyfin_vision_tagger.media import MediaError, is_incomplete, read_info

MEGABYTE = 1024 * 1024


def test_download_with_holes_is_incomplete(tmp_path):
    video = tmp_path / "Sea.mkv"
    with video.open("wb") as file:
        file.write(os.urandom(3 * MEGABYTE))
        file.truncate(8 * MEGABYTE)

    assert is_incomplete(video)
    with pytest.raises(MediaError, match="not complete yet"):
        read_info(video)


def test_whole_file_with_one_empty_place_is_complete(tmp_path):
    video = tmp_path / "Sea.mp4"
    data = bytearray(os.urandom(8 * MEGABYTE))
    data[: 64 * 1024] = bytes(64 * 1024)
    video.write_bytes(data)

    assert not is_incomplete(video)
