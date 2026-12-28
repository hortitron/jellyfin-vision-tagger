"""Finds the files this program made, for --clean. Files of other programs never get into the list."""

from pathlib import Path

from .artwork import FOLDER_COVER, is_ours, pictures_of
from .library import find_episode, find_videos
from .nfo import OURS, nfo_path, read_state

SERIES_PICTURES = ("poster.jpg", "backdrop.jpg")


def files_to_clean(path: Path) -> list[Path]:
    found = []
    folders = set()
    for video in find_videos(path):
        state = read_state(nfo_path(video))
        # A text the user has edited is the work of the user.
        if state.owner == OURS and not state.is_edited:
            found.append(nfo_path(video))
        found += pictures_of(video)
        # A single video must not take the files of its whole folder with it.
        if path.is_dir():
            folders |= folders_of(video, path)

    for folder in sorted(folders):
        found += our_folder_files(folder)
    return found


def folders_of(video: Path, root: Path) -> set[Path]:
    """Folders between the video and the root, both ends included."""
    folders = {root}
    folder = video.parent
    while folder != root and folder.is_relative_to(root):
        folders.add(folder)
        folder = folder.parent

    episode = find_episode(video)
    if episode and episode.show_folder and episode.show_folder.is_relative_to(root):
        folders.add(episode.show_folder)
    return folders


def our_folder_files(folder: Path) -> list[Path]:
    files = []
    for name in ("tvshow.nfo", "season.nfo"):
        if read_state(folder / name).owner == OURS:
            files.append(folder / name)
    for name in (FOLDER_COVER, *SERIES_PICTURES):
        if is_ours(folder / name):
            files.append(folder / name)
    return files
