"""Which parts of the sound are recognised, with a fake Whisper."""

from pathlib import Path
from types import SimpleNamespace

from jellyfin_vision_tagger import speech
from jellyfin_vision_tagger.speech import SECONDS_AROUND_FRAME, Words


class FakeWhisper:
    def __init__(self, texts):
        self.texts = list(texts)
        self.languages = []

    def transcribe(self, sound, vad_filter, language):
        assert vad_filter
        assert Path(sound).stat().st_size > 1000
        self.languages.append(language)
        text = self.texts.pop(0)
        segments = [SimpleNamespace(text=f" {text}")] if text else []
        return iter(segments), SimpleNamespace(language="uk")


def test_only_the_sound_around_frames_is_heard():
    pieces = speech.choose_pieces([100, 1000, 3000], duration=3600)

    assert [(piece.start, piece.end) for piece in pieces] == [(92.5, 107.5), (992.5, 1007.5), (2992.5, 3007.5)]


def test_nothing_is_heard_twice_or_beyond_the_end():
    pieces = speech.choose_pieces([2, 6, 10, 30], duration=33)

    for before, after in zip(pieces, pieces[1:], strict=False):
        assert before.end <= after.start
    assert pieces[0].start == 0
    assert pieces[-1].end == 33
    assert all(piece.end - piece.start <= SECONDS_AROUND_FRAME for piece in pieces)


def test_words_belong_to_their_frames_and_language_is_kept(monkeypatch, sample_video, tmp_path):
    whisper = FakeWhisper(["", "One", "Two"])
    monkeypatch.setattr(speech, "load_model", lambda name: whisper)
    monkeypatch.setattr(speech, "SECONDS_AROUND_FRAME", 1)

    heard = speech.SpeechReader("small").read(sample_video, [0.5, 1.5, 2.5], 3, tmp_path)

    assert heard == [Words(1.5, "One"), Words(2.5, "Two")]
    assert whisper.languages == [None, None, "uk"]


def test_long_speech_is_cut_at_words():
    heard = speech.shorten([Words(time, "bees and honey " * 100) for time in range(12)])

    assert len(heard) == 12
    assert sum(len(words.text) for words in heard) <= speech.LONGEST_TRANSCRIPT
    assert all(words.text.split()[-1] in {"bees", "and", "honey"} for words in heard)


def test_container_gets_another_command_for_the_package(monkeypatch):
    monkeypatch.delenv("JVT_IN_DOCKER", raising=False)
    assert speech.install_command() == "pip install faster-whisper"
    monkeypatch.setenv("JVT_IN_DOCKER", "1")
    assert "docker compose up" in speech.install_command()
