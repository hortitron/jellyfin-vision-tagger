import pytest

from jellyfin_vision_tagger import storyboard
from jellyfin_vision_tagger.cleanup import files_to_clean
from jellyfin_vision_tagger.describe import Description
from jellyfin_vision_tagger.nfo import FOREIGN, edit_nfo, nfo_path, read_description, read_state
from jellyfin_vision_tagger.runner import Job, Runner, WorkRules, needs_work


@pytest.fixture
def describe(config, store):
    def run(video, **options):
        runner = Runner(config, store)
        runner.add([Job(video=video, root=video.parent, **options)])
        return runner.run()

    return run


def test_frames_and_scene_notes_are_kept(describe, add_video):
    video = add_video("Sea.mp4")
    describe(video)

    board = storyboard.read(video)

    assert len(board.frames) == 4
    assert board.frames[0].note == "Colour bars appear"
    assert board.people[0].description == "A person behind the camera"
    assert storyboard.picture_of(video, 0).exists()
    assert storyboard.picture_of(video, 9) is None


def test_two_passes_say_where_a_person_is_seen(describe, config, add_video):
    config.frames.two_pass = True
    video = add_video("Sea.mp4")
    describe(video)

    board = storyboard.read(video)

    assert board.frames[1].note == "A comes in"
    assert board.people[0].time == board.frames[1].time


def test_preview_is_made_again_only_for_other_settings(add_video, config, monkeypatch):
    video = add_video("Sea.mp4")
    assert len(storyboard.make_preview(video, config.frames).frames) == 4

    monkeypatch.setattr(storyboard, "extract_frames", None)
    assert len(storyboard.make_preview(video, config.frames).frames) == 4
    monkeypatch.undo()


def test_edited_text_is_safe(describe, add_video, library):
    video = add_video("Sea.mp4")
    describe(video)
    path = nfo_path(video)
    before = path.read_text()

    edit_nfo(path, Description(title="Our sea", plot="We swam & laughed.", genres=["Family"], tags=["sea"]))

    text = read_description(path)
    assert (text.title, text.plot, text.genres, text.tags) == ("Our sea", "We swam & laughed.", ["Family"], ["sea"])
    assert "2024-07-15" in before and "2024-07-15" in path.read_text()
    assert read_state(path).is_edited
    assert not needs_work(video, WorkRules(redo=True), "see:4b")
    assert path not in files_to_clean(library)

    assert describe(video).failed == 1
    assert read_description(path).title == "Our sea"
    assert describe(video, overwrite_foreign=True).done == 1
    assert not read_state(path).is_edited


def test_foreign_nfo_cannot_be_edited(add_video):
    video = add_video("Sea.mp4")
    nfo_path(video).write_text("<movie><title>By hand</title></movie>")

    with pytest.raises(OSError):
        edit_nfo(nfo_path(video), Description(title="Other"))

    assert read_state(nfo_path(video)).owner == FOREIGN
    assert read_description(nfo_path(video)).title == "By hand"
