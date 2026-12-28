"""Finds videos and works out where each one belongs: series, season and episode.

Files are never renamed or moved. A number that is not in the name is never invented:
such a file stays a separate video of its folder.
"""

import re
from dataclasses import dataclass
from pathlib import Path

VIDEO_EXTENSIONS = {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".m4v", ".ts", ".mpg", ".mpeg"}

KINDS = {
    "auto": "Find series by episode numbers, everything else is general",
    "series": "TV series and other numbered episodes",
    "movie": "Films and short films",
    "talk": "Lectures, talks, courses",
    "event": "Celebrations, concerts, sport",
    "travel": "Trips and places",
    "screen": "Screen recordings",
    "general": "Anything else",
}

# "Show S01E02", "Show s1e2-e3", "Show S01E02E03"
SEASON_EPISODE = re.compile(
    r"(?<![a-z0-9])s(?P<season>\d{1,4})[ ._-]*e(?P<episode>\d{1,4})(?:[ ._]*-?[ ._]*e(?P<last>\d{1,4}))?(?!\d)",
    re.I,
)
# "Show 1x02". Three digits at most, so that 1920x1080 is not an episode.
CROSS_NUMBER = re.compile(r"(?<![a-z0-9])(?P<season>\d{1,2})x(?P<episode>\d{2,3})(?![a-z0-9])", re.I)
SEASON_FOLDER = re.compile(
    r"^(?:(?:season|series|сезон|staffel|saison|temporada)[ ._-]*(?P<after>\d{1,4})"
    r"|(?P<before>\d{1,4})[ ._-]*(?:season|сезон))\b",
    re.I,
)
SHORT_SEASON_FOLDER = re.compile(r"^s(?P<after>\d{1,4})$", re.I)
SPECIALS_FOLDER = re.compile(r"^(specials|спецвыпуски|спецвипуски)$", re.I)
# Only inside a season folder: "Episode 2", "Серия 2", "02 - Title"
EPISODE_WORD = re.compile(r"(?:episode|ep|серия|серія|эпизод|епізод|folge)[ ._-]*(?P<episode>\d{1,4})(?!\d)", re.I)
LEADING_NUMBER = re.compile(r"^(?P<episode>\d{1,3})(?=$|[ ._-])")

RELEASE_TAG = r"(?:\d{3,4}p|4k|uhd|x26[45]|h\.?26[45]|hevc|web-?dl|webrip|bluray|hdtv|ai[ ._-]?upscaled?)"
NAME_JUNK = re.compile(rf"\[[^\]]*\]|\b{RELEASE_TAG}\b", re.I)
# ".1080p.x265.Rus.Eng": without spaces, everything after the first tag is about the file, not about the video
RELEASE_TAIL = re.compile(rf"(?:^|[ ._-]){RELEASE_TAG}(?:[._-]\S*)?$", re.I)
DOT_AS_SPACE = re.compile(r"(?<=[^\W\d_])[._](?=\w{2,})")


@dataclass(frozen=True)
class Episode:
    show: str
    season: int
    number: int
    last_number: int
    # Title found in the file name, may be empty
    title: str
    # None when the folder holds several shows and does not belong to one of them
    show_folder: Path | None
    # None when episodes lie directly in the show folder
    season_folder: Path | None

    @property
    def code(self) -> str:
        code = f"S{self.season:02d}E{self.number:02d}"
        if self.last_number > self.number:
            code += f"-E{self.last_number:02d}"
        return code


@dataclass(frozen=True)
class EpisodeNumber:
    season: int
    first: int
    last: int
    text_before: str
    text_after: str


def find_videos(path: Path) -> list[Path]:
    """One video, or every video under a folder. Hidden files and folders are skipped."""
    if path.is_file():
        return [path] if is_video(path) else []

    videos = []
    for candidate in path.rglob("*"):
        if is_video(candidate) and not is_hidden(candidate, path):
            videos.append(candidate)
    return sorted(videos, key=natural_order)


def is_video(path: Path) -> bool:
    return path.suffix.lower() in VIDEO_EXTENSIONS and not path.name.startswith(".") and path.is_file()


def is_hidden(path: Path, root: Path) -> bool:
    return any(part.startswith(".") for part in path.relative_to(root).parts)


def natural_order(path: Path) -> list:
    """Sorts "Episode 2" before "Episode 10"."""
    parts = re.split(r"(\d+)", str(path).lower())
    # Pairs keep numbers and words comparable: (0, number) or (1, word)
    return [(0, int(part), "") if part.isdigit() else (1, 0, part) for part in parts]


def find_episode(video: Path) -> Episode | None:
    """The place of a video in its series, or None when it is not an episode."""
    season_folder = video.parent if season_of_folder(video.parent) is not None else None
    number = read_episode_number(video, season_folder)
    if number is None:
        return None

    title = clean_name(number.text_after)
    show_from_file = clean_name(number.text_before)
    if season_folder:
        show_folder = season_folder.parent
        show = clean_name(show_folder.name)
    elif is_one_show_folder(video.parent):
        show_folder = video.parent
        show = show_from_file or clean_name(show_folder.name)
    else:
        show_folder = None
        show = show_from_file
    return Episode(
        show=show,
        season=number.season,
        number=number.first,
        last_number=number.last,
        title=title,
        show_folder=show_folder,
        season_folder=season_folder,
    )


def read_episode_number(video: Path, season_folder: Path | None) -> EpisodeNumber | None:
    name = video.stem
    match = SEASON_EPISODE.search(name) or CROSS_NUMBER.search(name)
    if match:
        season = int(match["season"])
    elif season_folder:
        match = EPISODE_WORD.search(name) or LEADING_NUMBER.search(name)
        season = season_of_folder(season_folder)
    if not match:
        return None

    first = int(match["episode"])
    last_text = match.groupdict().get("last")
    last = int(last_text) if last_text else first
    return EpisodeNumber(
        season=season,
        first=first,
        last=max(first, last),
        text_before=name[: match.start()],
        text_after=name[match.end() :],
    )


def season_of_folder(folder: Path) -> int | None:
    if SPECIALS_FOLDER.match(folder.name):
        return 0
    match = SEASON_FOLDER.match(folder.name)
    if match:
        return int(match["after"] or match["before"])
    match = SHORT_SEASON_FOLDER.match(folder.name)
    return int(match["after"]) if match else None


def is_one_show_folder(folder: Path) -> bool:
    """True when all numbered files of the folder start with the same show name."""
    show_names = set()
    for file in folder.iterdir():
        if not is_video(file):
            continue
        number = read_episode_number(file, None)
        if number:
            show_names.add(clean_name(number.text_before).lower())
    return len(show_names) == 1


def previous_episode(video: Path, episode: Episode) -> Path | None:
    """The closest earlier episode of the same season that lies in the same folder."""
    closest = None
    closest_number = -1
    for file in video.parent.iterdir():
        if file == video or not is_video(file):
            continue
        other = find_episode(file)
        if other is None or other.show != episode.show or other.season != episode.season:
            continue
        if closest_number < other.number < episode.number:
            closest = file
            closest_number = other.number
    return closest


def clean_name(text: str) -> str:
    """File name part as a readable title: no codes, dots or [labels]."""
    text = RELEASE_TAIL.sub("", text)
    text = NAME_JUNK.sub(" ", text)
    text = DOT_AS_SPACE.sub(" ", text)
    if " " not in text.strip():
        text = re.sub(r"[._]+", " ", text)
    text = re.sub(r"\(\s*\)", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip(" -_.")


def folder_names_above(video: Path, root: Path, levels: int = 3) -> list[str]:
    """Names of the closest folders, from outer to inner, not going above the library folder."""
    try:
        folders = [root.name, *video.parent.relative_to(root).parts]
    except ValueError:
        folders = [video.parent.name]
    names = [clean_name(folder) for folder in folders]
    return [name for name in names if name][-levels:]


def sidecar(video: Path, ending: str) -> Path:
    """A file next to the video: sidecar(video, "-poster.jpg")."""
    return video.with_name(video.stem + ending)
