"""What the model saw: small frames of a video with notes about them. The admin page shows it.

Kept in the settings folder, not next to the videos, and readable only by the user.
"""

import dataclasses
import hashlib
import json
import shutil
import threading
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from .config import FrameSettings, home_folder
from .describe import Description
from .library import clean_name
from .media import Frame, extract_frames, read_info
from .temporary import temporary_folder

SMALL_WIDTH = 400
QUALITY = 72
OWNER_ONLY = 0o700
BOARD_FILE = "board.json"

# Two previews at once would only slow each other down.
preview_lock = threading.Lock()


@dataclass(frozen=True)
class BoardFrame:
    time: float
    file: str
    note: str = ""


@dataclass(frozen=True)
class BoardPerson:
    description: str
    # The frame where this person is seen first, None when the model did not say
    time: float | None = None


@dataclass(frozen=True)
class Storyboard:
    frames: list[BoardFrame]
    people: list[BoardPerson]
    # The settings the frames were taken with
    settings: str
    # Where an outside description came from, may be empty
    source: str = ""


def save_frames(video: Path, frames: list[Frame], settings: FrameSettings) -> None:
    """Makes small copies of the frames. Notes come later, from the model."""
    folder = folder_of(video)
    folder.parent.mkdir(mode=OWNER_ONLY, parents=True, exist_ok=True)
    folder.mkdir(mode=OWNER_ONLY, exist_ok=True)
    board_frames = []
    for index, frame in enumerate(frames):
        name = f"{index:02d}.jpg"
        with Image.open(frame.path) as image:
            small = image.convert("RGB")
        small.thumbnail((SMALL_WIDTH, SMALL_WIDTH))
        small.save(folder / name, quality=QUALITY)
        board_frames.append(BoardFrame(time=frame.time, file=name))
    write_board(video, Storyboard(board_frames, [], fingerprint(settings)))


def add_notes(video: Path, description: Description) -> None:
    board = read(video)
    if board is None:
        return
    note_by_time = {note.time: note.text for note in description.notes}
    frames = [dataclasses.replace(frame, note=note_by_time.get(frame.time, "")) for frame in board.frames]
    people = [BoardPerson(person.description, person.time) for person in description.people]
    write_board(video, Storyboard(frames, people, board.settings, description.source))


def read(video: Path) -> Storyboard | None:
    try:
        saved = json.loads((folder_of(video) / BOARD_FILE).read_text(encoding="utf-8"))
        frames = [BoardFrame(**frame) for frame in saved["frames"]]
        people = [BoardPerson(**person) for person in saved["people"]]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return Storyboard(frames, people, saved.get("settings", ""), saved.get("source", ""))


def make_preview(video: Path, settings: FrameSettings) -> Storyboard | None:
    """The frames the model would get, without asking the model."""
    with preview_lock:
        board = read(video)
        if board and board.settings == fingerprint(settings):
            return board
        with temporary_folder() as folder:
            frames = extract_frames(video, read_info(video), settings, folder)
            save_frames(video, frames, settings)
    return read(video)


def picture_of(video: Path, index: int) -> Path | None:
    board = read(video)
    if board is None or not 0 <= index < len(board.frames):
        return None
    return folder_of(video) / board.frames[index].file


def delete(video: Path) -> None:
    shutil.rmtree(folder_of(video), ignore_errors=True)


def write_board(video: Path, board: Storyboard) -> None:
    folder = folder_of(video)
    draft = folder / f"{BOARD_FILE}.tmp"
    saved = {"name": clean_name(video.stem), **dataclasses.asdict(board)}
    draft.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
    draft.replace(folder / BOARD_FILE)


def folder_of(video: Path) -> Path:
    name = hashlib.sha256(str(video.resolve()).encode()).hexdigest()[:24]
    return home_folder() / "storyboards" / name


def fingerprint(settings: FrameSettings) -> str:
    """Only the settings that change which frames are taken."""
    values = [settings.count, settings.method, settings.dense_start]
    values += [settings.skip_start_percent, settings.skip_end_percent]
    return " ".join(str(value) for value in values)
