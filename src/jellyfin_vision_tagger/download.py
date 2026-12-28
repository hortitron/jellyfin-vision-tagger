"""Downloads videos by link with yt-dlp, together with the description of the page."""

import subprocess
from pathlib import Path


class DownloadError(Exception):
    """The link could not be downloaded."""


def is_link(text: str) -> bool:
    return text.startswith(("http://", "https://"))


def download(link: str, folder: Path) -> list[Path]:
    """Returns the downloaded videos. The progress of yt-dlp goes straight to the terminal."""
    folder.mkdir(parents=True, exist_ok=True)
    command = [
        "yt-dlp",
        "--paths",
        str(folder),
        "--progress",
        "--write-info-json",
        "--no-write-playlist-metafiles",
    ]
    # "--" keeps a strange link from being read as an option.
    command += ["--print", "after_move:filepath", "--", link]
    try:
        result = subprocess.run(command, stdout=subprocess.PIPE, text=True)
    except FileNotFoundError as error:
        raise DownloadError("yt-dlp is not installed") from error

    files = [Path(line) for line in result.stdout.splitlines() if line.strip()]
    videos = [file for file in files if file.is_file()]
    if not videos:
        raise DownloadError(f"Nothing was downloaded from {link}")
    return videos
