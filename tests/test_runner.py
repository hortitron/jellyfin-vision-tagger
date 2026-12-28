import json
import sys
import threading
import time
from pathlib import Path
from xml.etree import ElementTree

import pytest
from PIL import Image

from jellyfin_vision_tagger.cleanup import files_to_clean
from jellyfin_vision_tagger.config import JellyfinServer, Library
from jellyfin_vision_tagger.describe import FIRST_PASS, LOOKING, SECOND_PASS
from jellyfin_vision_tagger.nfo import nfo_path, read_field, read_state
from jellyfin_vision_tagger.runner import PAUSED, Job, JobSettings, Runner, WorkRules, config_for, needs_work
from jellyfin_vision_tagger.speech import Words
from jellyfin_vision_tagger.steps import readable
from jellyfin_vision_tagger.store import DONE, Result

REFUSAL = "I'm sorry, but I can't help with that."


@pytest.fixture
def run(config, store, library):
    """run(video, ...) works through the videos and returns the runner."""

    def start(*videos, **job_options) -> Runner:
        runner = Runner(config, store)
        runner.add([Job(video=video, root=library, **job_options) for video in videos])
        runner.run()
        return runner

    return start


def test_movie_gets_nfo_and_pictures(run, add_video):
    video = add_video("Trips/Sea.mp4")

    runner = run(video)

    root = ElementTree.parse(nfo_path(video)).getroot()
    assert runner.progress.done == 1
    assert root.tag == "movie"
    assert root.findtext("title") == "Colour bars"
    assert root.findtext("premiered") == "2024-07-15"
    assert root.findtext("set/name") == "Trips"
    assert read_state(nfo_path(video)).model == "see:4b"
    names = {path.name for path in video.parent.glob("*.jpg")}
    backdrops = {"Sea-backdrop.jpg", "Sea-backdrop1.jpg", "Sea-backdrop2.jpg", "Sea-backdrop3.jpg"}
    assert names == {"Sea-poster.jpg", "Sea-thumb.jpg", *backdrops}


def test_series_keeps_its_structure(run, add_video, library, ollama):
    first = add_video("Show/Season 1/Show S01E01 Start.mp4")
    second = add_video("Show/Season 1/Show S01E02.mp4")

    run(first, second)

    episode = ElementTree.parse(nfo_path(first)).getroot()
    assert episode.tag == "episodedetails"
    assert episode.findtext("title") == "Start"
    assert episode.findtext("showtitle") == "Show"
    assert (episode.findtext("season"), episode.findtext("episode")) == ("1", "1")

    show = ElementTree.parse(library / "Show" / "tvshow.nfo").getroot()
    season = ElementTree.parse(library / "Show" / "Season 1" / "season.nfo").getroot()
    assert (show.tag, show.findtext("title")) == ("tvshow", "Show")
    assert (season.tag, season.findtext("seasonnumber")) == ("season", "1")
    assert (library / "Show" / "poster.jpg").exists()
    assert (library / "Show" / "Season 1" / "poster.jpg").exists()
    assert not (library / "Show" / "folder.jpg").exists()

    # The second episode knows what happened in the first one.
    second_question = ollama.questions()[1]["prompt"]
    assert "previous episode" in second_question
    assert "A counter runs in the corner." in second_question
    # Videos stay where they were.
    assert first.exists() and second.exists()


def test_double_episode(run, add_video):
    video = add_video("Show/Season 1/Show S01E03-E04.mp4")

    run(video)

    assert read_field(nfo_path(video), "episode") == "3"
    assert read_field(nfo_path(video), "episodenumberend") == "4"


def test_refusal_writes_nothing_and_can_be_repeated(run, add_video, ollama, store):
    video = add_video("Sea.mp4")
    ollama.next_answers = [json.dumps({"title": "x", "plot": REFUSAL})]

    runner = run(video)

    assert runner.progress.refused == 1
    assert not nfo_path(video).exists()
    assert store.problems()[0].status == "refused"

    run(video, model="see:other")

    assert read_state(nfo_path(video)).model == "see:other"
    assert store.problems() == []


def test_two_passes_use_two_models(run, add_video, config, ollama):
    config.frames.two_pass = True
    config.ollama.writer_model = "write:8b"
    video = add_video("Sea.mp4")

    run(video)

    look, write = ollama.questions()
    assert (look["model"], len(look["images"])) == ("see:4b", 4)
    assert (write["model"], len(write["images"])) == ("write:8b", 0)
    assert "bars are shown" in write["prompt"]
    assert read_state(nfo_path(video)).model == "see:4b + write:8b"


def test_less_frames_when_memory_is_short(run, add_video, config, ollama):
    config.frames.count = 8
    ollama.next_errors = ["model requires more system memory than is available"]
    video = add_video("Sea.mp4")

    runner = run(video)

    assert runner.progress.done == 1
    assert [len(question["images"]) for question in ollama.questions()] == [8, 4]


def test_foreign_files_stay(run, add_video):
    video = add_video("Sea.mp4")
    nfo_path(video).write_text("<movie><title>Mine</title></movie>")
    poster = video.with_name("Sea-poster.jpg")
    Image.new("RGB", (10, 10)).save(poster)
    poster_before = poster.read_bytes()

    assert not needs_work(video, WorkRules(redo=True), "see:4b")
    runner = run(video)

    assert runner.progress.failed == 1
    assert "Mine" in nfo_path(video).read_text()

    run(video, overwrite_foreign=True)

    assert "Mine" not in nfo_path(video).read_text()
    assert poster.read_bytes() == poster_before


def test_what_needs_work(run, add_video):
    video = add_video("Sea.mp4")
    assert needs_work(video, WorkRules(), "see:4b")

    run(video)

    assert not needs_work(video, WorkRules(), "see:4b")
    assert needs_work(video, WorkRules(redo=True), "see:4b")
    assert not needs_work(video, WorkRules(redo_other_model=True), "see:4b")
    assert needs_work(video, WorkRules(redo_other_model=True), "see:other")


def test_clean_finds_only_our_files(run, add_video, library):
    videos = [add_video("Show/Season 1/Show S01E01.mp4"), add_video("Trips/Sea.mp4"), add_video("Trips/Hills.mp4")]
    foreign_cover = library / "Show" / "Season 1" / "folder.jpg"
    Image.new("RGB", (10, 10)).save(foreign_cover)
    before = {*videos, foreign_cover}

    run(*videos)
    everything = {path for path in library.rglob("*") if path.is_file()}

    assert set(files_to_clean(library)) == everything - before
    assert (library / "Trips" / "folder.jpg") in everything


def test_broken_video_does_not_stop_the_others(run, add_video, library):
    broken = library / "Broken.mp4"
    broken.write_bytes(b"not a video")
    good = add_video("Sea.mp4")

    runner = run(broken, good)

    assert (runner.progress.failed, runner.progress.done) == (1, 1)
    assert "Broken.mp4" in runner.progress.last_error


def test_library_kind_chooses_prompt(run, add_video, config, library, ollama):
    config.libraries = [Library(path=str(library)), Library(path=str(library / "Talks"), kind="talk")]

    run(add_video("Talks/Bees.mp4"))

    assert "lecture" in ollama.questions()[0]["prompt"]


def test_site_info_reaches_the_model(run, add_video, ollama):
    video = add_video("Sea.mp4")
    info = {"title": "Black Sea", "uploader": "Anna", "upload_date": "20230102", "description": "See https://x.y"}
    video.with_name("Sea.info.json").write_text(json.dumps(info))

    run(video)

    prompt = ollama.questions()[0]["prompt"]
    assert "Title: Black Sea" in prompt
    assert "https://x.y" not in prompt
    assert read_field(nfo_path(video), "premiered") == "2023-01-02"
    assert read_field(nfo_path(video), "studio") == "Anna"


def test_speech_is_optional(run, add_video, config, ollama, monkeypatch):
    heard = [Words(1, "Hello bees")]
    monkeypatch.setattr("jellyfin_vision_tagger.speech.SpeechReader.read", lambda self, *sound: heard)

    run(add_video("One.mp4"))
    assert "Hello bees" not in ollama.questions()[-1]["prompt"]

    config.speech.enabled = True
    run(add_video("Two.mp4"))
    assert "0:01: Hello bees" in ollama.questions()[-1]["prompt"]


def test_speech_without_package_is_a_clear_error(run, add_video, config, monkeypatch):
    # The same result on a computer that has the package
    monkeypatch.setitem(sys.modules, "faster_whisper", None)
    config.speech.enabled = True

    runner = run(add_video("Sea.mp4"))

    assert "pip install faster-whisper" in runner.progress.last_error


def test_pause_resume_and_stop(config, store, add_video, library):
    runner = Runner(config, store, say=lambda text: None)
    runner.add([Job(video=add_video(f"{number}.mp4"), root=library) for number in range(3)])
    runner.pause()
    worker = threading.Thread(target=runner.run)
    worker.start()

    while runner.current_state() != PAUSED:
        pass
    assert runner.progress.done == 0

    runner.stop_after_current()
    worker.join(timeout=20)
    assert not worker.is_alive()
    assert runner.progress.done == 0
    assert runner.waiting_jobs() == []


def start_with_thinking_model(config, store, ollama, videos, library) -> tuple[Runner, threading.Thread]:
    ollama.may_answer.clear()
    runner = Runner(config, store, say=lambda text: None)
    runner.add([Job(video=video, root=library) for video in videos])
    worker = threading.Thread(target=runner.run)
    worker.start()
    wait_until(lambda: runner.progress.stage == LOOKING)
    return runner, worker


def wait_until(condition) -> None:
    deadline = time.monotonic() + 15
    while not condition():
        assert time.monotonic() < deadline, "It took too long"
        time.sleep(0.01)


def test_stop_now_does_not_wait_for_the_model(config, store, ollama, add_video, library):
    videos = [add_video(f"{number}.mp4") for number in range(3)]
    runner, worker = start_with_thinking_model(config, store, ollama, videos, library)

    runner.stop_now()
    worker.join(timeout=5)

    assert not worker.is_alive()
    assert runner.waiting_jobs() == []
    assert not any(nfo_path(video).exists() for video in videos)
    # A stopped video is neither done nor broken
    assert store.recent(10) == []
    assert runner.progress.last_error == ""


def test_removed_video_makes_room_for_the_next(config, store, ollama, add_video, library):
    first, second, third = [add_video(f"{number}.mp4") for number in range(3)]
    runner, worker = start_with_thinking_model(config, store, ollama, [first, second, third], library)

    assert runner.steps_ahead(first) == ["Writing NFO and pictures"]
    assert runner.steps_ahead(second) == []
    runner.remove_waiting(third)
    # The page is late: this video is not in work
    runner.remove_current(second)
    assert not runner.is_breaking_off()
    runner.remove_current(first)
    ollama.may_answer.set()
    worker.join(timeout=15)

    assert not nfo_path(first).exists()
    assert nfo_path(second).exists()
    assert not nfo_path(third).exists()


def test_steps_tell_what_was_done(config, store, add_video, library):
    config.frames.two_pass = True
    runner = Runner(config, store, say=lambda text: None)

    runner.prepare(Job(video=add_video("Sea.mp4"), root=library))

    steps = runner.progress.steps.all
    assert [step.name for step in steps] == ["Reading the video", "Taking frames", FIRST_PASS, SECOND_PASS]
    assert "frames" in steps[1].note
    assert steps[2].model == config.ollama.vision_model
    assert "Colour bars" in readable(steps[3].text)


def test_half_written_answer_is_readable():
    answer = '{"title": "The \\"Sea\\"", "tags": ["blue", "wa'

    assert readable(answer) == 'title: The "Sea"\ntags: blue\nwa'
    assert readable("I cannot") == "I cannot"


def test_jellyfin_reads_changed_files(run, add_video, config, jellyfin):
    config.jellyfin = [JellyfinServer("home", "Home", jellyfin.url, jellyfin.KEY)]
    jellyfin.items = [
        {"Id": "sea", "Kind": "Episode", "Path": "/media/Trips/Sea.mp4"},
        {"Id": "other", "Kind": "Episode", "Path": "/media/Other/Sea.mp4"},
    ]

    runner = run(add_video("Trips/Sea.mp4"))

    assert jellyfin.scans == 1
    assert jellyfin.refreshed() == ["sea"]
    assert runner.progress.last_error == ""


def test_every_server_gets_the_new_data(run, add_video, config, jellyfin):
    """A server that is switched off is an error, but the next one is still updated."""
    config.jellyfin = [
        JellyfinServer("off", "Attic", "http://127.0.0.1:9", "key"),
        JellyfinServer("quiet", "Quiet", jellyfin.url, "wrong", rescan_after=False),
        JellyfinServer("home", "Home", jellyfin.url, jellyfin.KEY),
    ]
    jellyfin.items = [{"Id": "sea", "Kind": "Episode", "Path": "/media/Trips/Sea.mp4"}]

    runner = run(add_video("Trips/Sea.mp4"))

    assert jellyfin.refreshed() == ["sea"]
    assert runner.progress.last_error_about == "Attic"
    assert [note.server for note in runner.progress.server_notes] == ["Home"]


def test_choices_of_a_job_are_on_top_of_the_settings(config):
    config.ollama.big_model = "big:model"
    chosen = JobSettings(preset="max", prompt_set="Family", language="Polish", speech=True, speech_model="tiny")
    job = Job(Path("Sea.mp4"), Path("."), model="see:other", search=True, settings=chosen)

    result = config_for(job, config)

    assert result.frames.two_pass
    assert result.ollama.vision_model == "see:other"
    assert result.output.prompt_set == "Family"
    assert result.output.language == "Polish"
    assert result.speech.enabled
    assert result.speech.model == "tiny"
    assert result.lookup.enabled
    assert not config.frames.two_pass
    assert not config.speech.enabled


def test_stop_now_does_not_wait_for_jellyfin(config, store, ollama, add_video, library, jellyfin, monkeypatch):
    config.jellyfin = [JellyfinServer("home", "Home", jellyfin.url, jellyfin.KEY)]
    # The scan never ends
    monkeypatch.setattr("jellyfin_vision_tagger.jellyfin.Jellyfin._last_scan_end", lambda self: "")
    runner = Runner(config, store, say=lambda text: None)
    runner.add([Job(video=add_video("Sea.mp4"), root=library)])
    worker = threading.Thread(target=runner.run)
    worker.start()
    wait_until(lambda: jellyfin.scans == 1)

    runner.stop_now()
    worker.join(timeout=5)

    assert not worker.is_alive()
    assert runner.progress.done == 1
    assert runner.progress.last_error == ""
    assert runner.progress.note == ""


def test_time_left_follows_the_model_of_the_job(config, store, add_video, library):
    """The model of the settings was slow, but the job works with another one."""
    slow = config.ollama.vision_model
    store.save(Result(Path("old.mp4"), DONE, slow, seconds=1200, frames=config.frames.count))
    runner = Runner(config, store, say=lambda text: None)
    first, second, third = [add_video(f"{number}.mp4") for number in range(3)]

    runner.add([Job(video=first, root=library)])
    assert runner.seconds_left() == pytest.approx(1200)
    runner.remove_waiting(first)

    runner.add([Job(video=first, root=library, model="fast:model")])
    assert runner.seconds_left() is None
    runner.run()
    runner.add([Job(video=video, root=library, model="fast:model") for video in (second, third)])
    assert 0 < runner.seconds_left() < 60
