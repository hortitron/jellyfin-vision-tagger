import copy

import pytest

from jellyfin_vision_tagger.jellyfin import JellyfinError
from jellyfin_vision_tagger.priority import apply_priority, has_backup, plan_priority, restore

HOME = "home"
SHOWS = "a656b907eb3a73532e40e44b968d0225"
FILMS = "b656b907eb3a73532e40e44b968d0225"
AVAILABLE = {
    "TypeOptions": [
        {
            "Type": "Episode",
            "MetadataFetchers": [{"Name": "TheMovieDb"}],
            "ImageFetchers": [{"Name": "TheMovieDb"}, {"Name": "Screen Grabber"}],
        }
    ]
}


class JellyfinWithOptions:
    """Only the three calls that change options."""

    def __init__(self):
        self.options = {
            SHOWS: {"DisabledLocalMetadataReaders": ["Nfo"], "MetadataSavers": ["Nfo"], "TypeOptions": []},
            FILMS: {"MetadataSavers": ["Nfo"]},
        }

    def library_settings(self):
        libraries = []
        for library_id, options in self.options.items():
            libraries.append({"ItemId": library_id, "Name": library_id[:1], "LibraryOptions": options})
        return copy.deepcopy(libraries)

    def available_options(self, collection_type):
        return AVAILABLE

    def save_library_options(self, library_id, options):
        self.options[library_id] = options


@pytest.fixture
def server():
    return JellyfinWithOptions()


def test_plan_changes_nothing(server):
    before = copy.deepcopy(server.options)

    plan = plan_priority(server, SHOWS, without_internet=True)

    assert len(plan.changes) == 4
    assert server.options == before
    assert not has_backup(HOME, SHOWS)


def test_apply_changes_one_library_only(server):
    films_before = copy.deepcopy(server.options[FILMS])

    apply_priority(server, HOME, plan_priority(server, SHOWS, without_internet=False))

    shows = server.options[SHOWS]
    assert shows["LocalMetadataReaderOrder"] == ["Nfo"]
    assert shows["DisabledLocalMetadataReaders"] == []
    assert shows["MetadataSavers"] == []
    assert shows["TypeOptions"] == []
    assert server.options[FILMS] == films_before
    assert plan_priority(server, SHOWS, without_internet=False).changes == []


def test_internet_sources_go_but_frames_stay(server):
    apply_priority(server, HOME, plan_priority(server, SHOWS, without_internet=True))

    episode = server.options[SHOWS]["TypeOptions"][0]
    assert episode == {"Type": "Episode", "ImageFetchers": ["Screen Grabber"], "MetadataFetchers": []}


def test_restore_returns_to_the_very_first_settings(server):
    before = copy.deepcopy(server.options[SHOWS])
    apply_priority(server, HOME, plan_priority(server, SHOWS, without_internet=False))
    apply_priority(server, HOME, plan_priority(server, SHOWS, without_internet=True))

    restore(server, HOME, SHOWS)

    assert server.options[SHOWS] == before
    with pytest.raises(JellyfinError):
        restore(server, HOME, SHOWS)


@pytest.mark.parametrize("library_id", ["../../config", "c656b907eb3a73532e40e44b968d0225"])
def test_unknown_library(server, library_id):
    with pytest.raises(JellyfinError):
        plan_priority(server, library_id, without_internet=False)
    with pytest.raises(JellyfinError):
        restore(server, HOME, library_id)


def test_same_library_id_on_two_servers():
    """Jellyfin makes the id from the name of the library, so two servers often have the same one."""
    first, second = JellyfinWithOptions(), JellyfinWithOptions()
    second.options[SHOWS] = {"MetadataSavers": ["Second"]}
    apply_priority(first, "first", plan_priority(first, SHOWS, False))
    apply_priority(second, "second", plan_priority(second, SHOWS, False))

    restore(second, "second", SHOWS)

    assert second.options[SHOWS] == {"MetadataSavers": ["Second"]}
    assert has_backup("first", SHOWS)
    assert not has_backup("second", SHOWS)
