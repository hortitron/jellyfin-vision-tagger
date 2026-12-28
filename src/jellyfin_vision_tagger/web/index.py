"""The list of videos for the page. It lives in memory, so that a slow network disk does not slow the page down."""

import contextlib
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from ..config import load_config
from ..library import Episode, clean_name, find_episode, find_videos
from ..nfo import MISSING, nfo_path, read_description, read_state

PAUSE_SECONDS = 60
# A disk that needs long is asked less often.
PAUSE_PER_WORK = 10


@dataclass(frozen=True)
class Entry:
    video: Path
    episode: Episode | None
    # MISSING, OURS or FOREIGN, see nfo.py
    owner: str
    is_edited: bool
    # Title from the NFO, empty when there is none or it only repeats the number
    title: str

    @property
    def name(self) -> str:
        return self.title or clean_name(self.video.stem) or self.video.stem


@dataclass(frozen=True)
class Group:
    """Videos of one folder."""

    folder: Path
    library: Path
    entries: list[Entry]

    @property
    def name(self) -> str:
        episode = self.entries[0].episode
        folder = episode.show_folder if episode and episode.show_folder else self.folder
        return clean_name(folder.name) or folder.name

    @property
    def season(self) -> int | None:
        episode = self.entries[0].episode
        return episode.season if episode and episode.show_folder else None


class LibraryIndex:
    def __init__(self):
        self.version = 0
        self.is_ready = False
        self._entries: dict[Path, Entry] = {}
        self._library_by_video: dict[Path, Path] = {}
        self._lock = threading.Lock()
        self._read_now = threading.Event()
        threading.Thread(target=self._loop, daemon=True).start()

    def read_soon(self) -> None:
        self._read_now.set()

    def groups(self) -> list[Group]:
        with self._lock:
            entries = list(self._entries.values())
            library_by_video = dict(self._library_by_video)
        groups: dict[Path, Group] = {}
        for entry in entries:
            folder = entry.video.parent
            if folder not in groups:
                groups[folder] = Group(folder, library_by_video[entry.video], [])
            groups[folder].entries.append(entry)
        return list(groups.values())

    def entries_under(self, folder: Path) -> list[Entry]:
        with self._lock:
            return [entry for entry in self._entries.values() if entry.video.is_relative_to(folder)]

    def first_new(self) -> Entry | None:
        """The next video without metadata, or simply the first one."""
        with self._lock:
            entries = list(self._entries.values())
        for entry in entries:
            if entry.owner == MISSING:
                return entry
        return entries[0] if entries else None

    def update(self, video: Path) -> None:
        """Reads one video again: after work or after an edit."""
        entry = read_entry(video)
        with self._lock:
            if video in self._entries:
                self._entries[video] = entry
                self.version += 1

    def read_all(self) -> None:
        entries = {}
        library_by_video = {}
        for library in load_config().libraries:
            folder = Path(library.path)
            for video in find_videos(folder):
                if video not in entries:
                    entries[video] = read_entry(video)
                    library_by_video[video] = folder
        with self._lock:
            if entries != self._entries or not self.is_ready:
                self.version += 1
            self._entries = entries
            self._library_by_video = library_by_video
            self.is_ready = True

    def _loop(self) -> None:
        while True:
            self._read_now.clear()
            started_at = time.monotonic()
            # When a disk goes away, the old list stays until it is back.
            with contextlib.suppress(OSError):
                self.read_all()
            spent = time.monotonic() - started_at
            self._read_now.wait(timeout=max(PAUSE_SECONDS, spent * PAUSE_PER_WORK))


def read_entry(video: Path) -> Entry:
    episode = find_episode(video)
    state = read_state(nfo_path(video))
    title = "" if state.owner == MISSING else read_description(nfo_path(video)).title
    if episode and title == f"Episode {episode.number}":
        title = ""
    return Entry(video, episode, state.owner, state.is_edited, title)
