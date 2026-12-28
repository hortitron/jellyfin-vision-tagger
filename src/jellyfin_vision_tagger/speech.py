"""Optional: speech to text on this computer with faster-whisper.

Off by default. Install with: pip install faster-whisper.
The Whisper model is downloaded once from Hugging Face, the sound never leaves the computer.
Only the seconds around every frame are recognised: the model gets a picture together with the words said over it.
"""

import os
from dataclasses import dataclass
from pathlib import Path

from . import stopping
from .media import MediaError, run_tool
from .network import is_isolated
from .text import Text

LONGEST_TRANSCRIPT = 6000
SECONDS_AROUND_FRAME = 15
SHORTEST_PIECE = 1
SOUND_TIMEOUT = 120
INSTALL = "pip install faster-whisper"
# Inside a container a package would be lost with the next start, so the image is built again.
INSTALL_IN_DOCKER = 'EXTRAS="[speech]" docker compose up -d --build'


class SpeechError(Exception):
    """Speech was asked for but cannot be recognised."""


@dataclass(frozen=True)
class Piece:
    """Seconds of the sound that belong to one frame."""

    frame_time: float
    start: float
    end: float


@dataclass(frozen=True)
class Words:
    frame_time: float
    text: str


class SpeechReader:
    def __init__(self, model_name: str):
        self.model_name = model_name
        self._model = None

    def read(self, video: Path, frame_times: list[float], duration: float, folder: Path) -> list[Words]:
        """The words around every frame. The sound is kept in the folder until the caller removes it."""
        if self._model is None:
            self._model = load_model(self.model_name)

        heard = []
        language = None
        for piece in choose_pieces(frame_times, duration):
            stopping.check()
            sound = folder / "speech.wav"
            if not save_sound(video, piece, sound):
                continue
            # The voice filter skips silence and music, otherwise Whisper invents words there.
            segments, details = self._model.transcribe(str(sound), vad_filter=True, language=language)
            text = " ".join(segment.text.strip() for segment in segments)
            if text:
                heard.append(Words(piece.frame_time, text))
                # One language for the whole video: a short piece alone is easily taken for another one.
                language = details.language
        return shorten(heard)


def install_command() -> str:
    return INSTALL_IN_DOCKER if os.environ.get("JVT_IN_DOCKER") else INSTALL


def is_installed() -> bool:
    try:
        import faster_whisper  # noqa: F401
    except ImportError:
        return False
    return True


def load_model(name: str):
    try:
        from faster_whisper import WhisperModel
    except ImportError as error:
        raise SpeechError(
            Text("The package for speech is not installed: {command}", command=install_command())
        ) from error
    only_local = is_isolated()
    try:
        return WhisperModel(name, device="auto", compute_type="int8", local_files_only=only_local)
    except Exception as error:
        if only_local:
            raise SpeechError(
                Text("The Whisper model {name} is not on this computer, and the program is isolated", name=name)
            ) from error
        raise SpeechError(Text("The Whisper model {name} could not be loaded", name=name)) from error


def choose_pieces(frame_times: list[float], duration: float) -> list[Piece]:
    """Frames that are close together share the time between them, so that nothing is heard twice."""
    pieces = []
    heard_until = 0.0
    for time in sorted(frame_times):
        start = max(time - SECONDS_AROUND_FRAME / 2, heard_until)
        end = min(time + SECONDS_AROUND_FRAME / 2, duration)
        if end - start >= SHORTEST_PIECE:
            pieces.append(Piece(time, start, end))
            heard_until = end
    return pieces


def save_sound(video: Path, piece: Piece, target: Path) -> bool:
    command = ["ffmpeg", "-v", "error", "-y", "-ss", f"{piece.start:.2f}", "-i", str(video)]
    command += ["-t", f"{piece.end - piece.start:.2f}", "-vn", "-ac", "1", "-ar", "16000", str(target)]
    try:
        return run_tool(command, SOUND_TIMEOUT).returncode == 0
    except MediaError:
        return False


def shorten(heard: list[Words]) -> list[Words]:
    """Every frame keeps some of its words, however long the talk is."""
    if not heard:
        return []
    longest = LONGEST_TRANSCRIPT // len(heard)
    return [Words(words.frame_time, cut_at_word(words.text, longest)) for words in heard]


def cut_at_word(text: str, longest: int) -> str:
    if len(text) <= longest:
        return text
    return text[:longest].rsplit(" ", 1)[0]
