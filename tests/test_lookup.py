import pytest

from jellyfin_vision_tagger import lookup
from jellyfin_vision_tagger.config import LookupSettings
from jellyfin_vision_tagger.library import Episode
from jellyfin_vision_tagger.runner import Job, Runner

WIKIPEDIA_ANSWER = {
    "query": {
        "pages": [
            {"index": 2, "title": "Colour bars (television)", "extract": "A test pattern used by engineers."},
            {"index": 1, "title": "Something else entirely", "extract": "Not this one."},
        ]
    }
}


@pytest.fixture
def outside(monkeypatch):
    """Answers instead of the internet: part of the address -> answer. Remembers the addresses."""
    answers = {}
    asked = []

    def read_json(address, headers):
        asked.append(address)
        for part, answer in answers.items():
            if part in address:
                return answer
        raise OSError("no network")

    monkeypatch.setattr(lookup, "read_json", read_json)
    answers["wikipedia"] = WIKIPEDIA_ANSWER
    return answers, asked


def test_nothing_is_asked_while_it_is_off(outside):
    assert lookup.look_up("Colour bars", None, LookupSettings()) is None
    assert outside[1] == []


def test_only_a_title_with_the_same_words_is_accepted(outside):
    found = lookup.look_up("Colour bars", None, LookupSettings(enabled=True, wikipedia="uk"))

    assert (found.title, found.source) == ("Colour bars (television)", "Wikipedia")
    assert outside[1][0].startswith("https://uk.wikipedia.org/")
    assert lookup.look_up("Grandma at the sea", None, LookupSettings(enabled=True)) is None


@pytest.mark.parametrize("name", ["IMG 2041", "VID_20240715", "00012", "DSC0001", "", "  "])
def test_camera_names_are_not_searched(outside, name):
    assert lookup.look_up(name, None, LookupSettings(enabled=True)) is None
    assert outside[1] == []


def test_episode_from_tmdb(outside):
    answers, _ = outside
    answers["/search/tv"] = {"results": [{"id": 7, "name": "Garden Diary", "overview": "A series."}]}
    answers["/tv/7/season/1/episode/2"] = {"name": "Rain", "overview": "It rains."}
    episode = Episode("Garden Diary", 1, 2, 2, "", None, None)

    found = lookup.look_up("Garden Diary", episode, LookupSettings(enabled=True, tmdb_key="k"))

    assert (found.title, found.text, found.source) == ("Garden Diary: Rain", "It rains.", "TMDb")


def test_a_failed_search_does_not_stop_the_work(monkeypatch):
    def broken(address, headers):
        raise TimeoutError

    monkeypatch.setattr(lookup, "read_json", broken)
    assert lookup.look_up("Colour bars", None, LookupSettings(enabled=True, tmdb_key="k")) is None


def test_found_text_reaches_the_model(outside, config, store, add_video, ollama):
    config.lookup.enabled = True
    config.frames.two_pass = True
    video = add_video("IMG_2041.mp4")
    runner = Runner(config, store)
    runner.add([Job(video=video, root=video.parent)])

    assert runner.run().done == 1

    # The camera name was not searched, the words of the vision model were.
    assert "A test pattern used by engineers." in ollama.questions()[1]["prompt"]
    assert len(outside[1]) == 1
