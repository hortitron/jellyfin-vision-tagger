from pathlib import Path

import pytest

from jellyfin_vision_tagger.library import find_episode, find_videos, previous_episode


def make(library: Path, name: str) -> Path:
    path = library / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"video")
    return path


@pytest.mark.parametrize(
    ("name", "code", "title"),
    [
        ("Show/Season 1/Show S01E02 The Cave.mkv", "S01E02", "The Cave"),
        ("Show/Season 1/Show.S01E02.The.Cave.1080p.mkv", "S01E02", "The Cave"),
        ("Show/Season 1/Show.S01E02.AI UPSCALE.1080p.x265.Rus.Ukr.Eng.mkv", "S01E02", ""),
        ("Show/Season 1/Show S01E02 The Cave 720p with Anna.mkv", "S01E02", "The Cave with Anna"),
        ("Show/Season 01/show s1e2.mkv", "S01E02", ""),
        ("Show/Season 1/Show 1x02.mkv", "S01E02", ""),
        ("Show/Season 2/02 - The Cave.mkv", "S02E02", "The Cave"),
        ("Show/Season 2/Episode 12.mkv", "S02E12", ""),
        ("Show/Сезон 3/Серия 4.mkv", "S03E04", ""),
        ("Show/Сезон 3/Серія 4.mkv", "S03E04", ""),
        ("Show/2 сезон/05.mkv", "S02E05", ""),
        ("Show/S04/Show S04E01-E02.mkv", "S04E01-E02", ""),
        ("Show/S04/Show S04E01E02.mkv", "S04E01-E02", ""),
        ("Show/Specials/Show S00E01.mkv", "S00E01", ""),
        ("Show/Show S01E02.mkv", "S01E02", ""),
    ],
)
def test_reads_place_in_series(library, name, code, title):
    episode = find_episode(make(library, name))

    assert episode.code == code
    assert episode.title == title
    assert episode.show.lower() == "show"
    assert episode.show_folder == library / "Show"


@pytest.mark.parametrize(
    "name",
    [
        "Trips/Sea 2024.mp4",
        "Trips/02 - Beach.mp4",
        "Trips/clip 1920x1080.mp4",
        "Trips/IMG_1234.mov",
        "Trips/Class1e2.mp4",
    ],
)
def test_number_is_not_invented(library, name):
    assert find_episode(make(library, name)) is None


def test_mixed_folder_belongs_to_no_show(library):
    first = make(library, "Downloads/Alpha S01E01.mkv")
    make(library, "Downloads/Beta S01E01.mkv")

    episode = find_episode(first)

    assert episode.show == "Alpha"
    assert episode.show_folder is None


def test_previous_episode_skips_gaps_and_other_shows(library):
    first = make(library, "Mix/Alpha S01E01.mkv")
    make(library, "Mix/Beta S01E03.mkv")
    fourth = make(library, "Mix/Alpha S01E04.mkv")

    assert previous_episode(fourth, find_episode(fourth)) == first
    assert previous_episode(first, find_episode(first)) is None


def test_finds_videos_in_natural_order_without_hidden_files(library):
    for name in ("Episode 10.mkv", "Episode 2.mkv", "._Episode 2.mkv", ".trash/Episode 1.mkv", "note.txt"):
        make(library, name)

    names = [video.name for video in find_videos(library)]

    assert names == ["Episode 2.mkv", "Episode 10.mkv"]
