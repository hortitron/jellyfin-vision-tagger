from pathlib import Path

import pytest

from jellyfin_vision_tagger.describe import Description
from jellyfin_vision_tagger.jellyfin import Jellyfin, JellyfinError, find_item
from jellyfin_vision_tagger.nfo import nfo_path, season_nfo, show_nfo


def test_good_connection(jellyfin):
    client = Jellyfin(jellyfin.url + "/", jellyfin.KEY)

    assert client.check() == "Home 10.11.0"
    assert client.libraries()[0].folders == ["/media/Trips"]


@pytest.mark.parametrize(("key", "message"), [("", "empty"), ("wrong", "does not accept this API key")])
def test_wrong_key(jellyfin, key, message):
    with pytest.raises(JellyfinError, match=message):
        Jellyfin(jellyfin.url, key).check()


@pytest.mark.parametrize("url", ["http://127.0.0.1:9", "not an address", "file:///etc/passwd"])
def test_wrong_address(url):
    with pytest.raises(JellyfinError, match="Nothing answers|must begin with"):
        Jellyfin(url, "key").check()


def test_other_program_at_the_address(ollama):
    with pytest.raises(JellyfinError):
        Jellyfin(ollama.url, "key").check()


def test_same_names_in_different_folders():
    items = [{"Id": "1", "Path": "/media/A/01.mp4"}, {"Id": "2", "Path": "/media/B/01.mp4"}]

    assert find_item(items, Path("/home/me/B/01.mp4"), ["/media"]) == "2"
    assert find_item(items, Path("/home/me/C/01.mp4"), ["/media"]) is None


@pytest.mark.parametrize(
    "path, found",
    [
        ("/home/me/Boats/Season 1/S01E01.mkv", "boats"),
        # The only S01E01.mkv on the server, but of another series.
        ("/home/me/Trains/Season 1/S01E01.mkv", None),
        ("/home/me/S01E01.mkv", None),
    ],
)
def test_the_whole_path_inside_the_library_must_match(path, found):
    items = [{"Id": "boats", "Path": "/media/Boats/Season 1/S01E01.mkv"}]

    assert find_item(items, Path(path), ["/media"]) == found


def test_a_file_directly_in_the_library_needs_the_same_folder_name():
    items = [{"Id": "1", "Path": "/data/Trips/Sea.mp4"}]

    assert find_item(items, Path("/home/me/Trips/Sea.mp4"), ["/data/Trips"]) == "1"
    assert find_item(items, Path("/home/me/Other/Sea.mp4"), ["/data/Trips"]) is None


def test_the_same_path_in_two_libraries_is_not_certain():
    items = [{"Id": "1", "Path": "/a/Trips/Sea.mp4"}, {"Id": "2", "Path": "/b/Trips/Sea.mp4"}]

    assert find_item(items, Path("/home/me/Trips/Sea.mp4"), ["/a", "/b"]) is None


def test_letters_and_slashes_may_differ():
    items = [{"Id": "1", "Path": "D:\\Media\\Мой фильм.mp4"}]

    assert find_item(items, Path("/mnt/Media/Мой фильм.mp4"), ["D:\\Media"]) == "1"


def test_a_season_keeps_the_numbers_of_its_episodes(jellyfin, tmp_path):
    """ "Replace all" empties an item in Jellyfin, for a folder also the videos inside. So it is never used."""
    season = tmp_path / "Trips" / "Season 1"
    season.mkdir(parents=True)
    (season / "season.nfo").write_text(season_nfo(Description(plot="By the sea", tags=["sea"]), 1), encoding="utf-8")
    jellyfin.items = [
        {"Id": "season", "Kind": "Folder", "Path": "/media/Trips/Season 1"},
        {"Id": "video", "Kind": "Episode", "Path": "/media/Trips/Season 1/S01E01.mp4"},
    ]

    refreshed = Jellyfin(jellyfin.url, jellyfin.KEY).refresh([season / "S01E01.mp4", season])

    assert refreshed == 2
    refreshes = {path.split("/")[2]: path for _, path, _ in jellyfin.requests if "/Refresh?" in path}
    assert set(refreshes) == {"video", "season"}
    for path in refreshes.values():
        assert "replaceAllMetadata=false" in path
        assert "replaceAllImages=false" in path
    saved = [body for method, path, body in jellyfin.requests if method == "POST" and path == "/Items/season"]
    assert saved == [
        {
            "Id": "season",
            "Name": "Old",
            "IndexNumber": 1,
            "Tags": ["mine"],
            "Overview": "By the sea",
            "Taglines": [],
            "Genres": [],
        }
    ]


def test_text_of_a_foreign_folder_is_not_written(jellyfin, tmp_path):
    show = tmp_path / "Trips" / "Boats"
    show.mkdir(parents=True)
    (show / "tvshow.nfo").write_text("<tvshow><plot>Not ours</plot></tvshow>")
    jellyfin.items = [{"Id": "show", "Kind": "Folder", "Path": "/media/Trips/Boats"}]

    Jellyfin(jellyfin.url, jellyfin.KEY).refresh([show])

    assert jellyfin.refreshed() == ["show"]
    assert not [path for method, path, _ in jellyfin.requests if method == "POST" and path == "/Items/show"]


def test_text_of_a_video_is_written_with_its_tags(jellyfin, add_video):
    video = add_video("Trips/Sea.mp4")
    description = Description(title="At sea", plot="Waves", genres=["Travel"], tags=["sea"])
    nfo_path(video).write_text(show_nfo(description), encoding="utf-8")
    jellyfin.items = [{"Id": "sea", "Kind": "Episode", "Path": "/media/Trips/Sea.mp4"}]

    assert Jellyfin(jellyfin.url, jellyfin.KEY).refresh([video]) == 1

    saved = [body for method, path, body in jellyfin.requests if method == "POST" and path == "/Items/sea"]
    assert [(item["Name"], item["Overview"], item["Tags"]) for item in saved] == [("At sea", "Waves", ["sea"])]
    # Everything else goes back as it was.
    assert saved[0]["IndexNumber"] == 1
