"""NFO files: movie for separate videos, episodedetails, season and tvshow for series.

Our files carry a comment with the version and the model. A file without it was made by
somebody else (a person, a scraper, Jellyfin itself) and is never overwritten.
"""

import re
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree

from .describe import Description
from .library import Episode, sidecar
from .text import Text

NFO_VERSION = 1
MARKER = re.compile(
    r"<!-- jellyfin-vision-tagger v(?P<version>\d+) model: (?P<model>.*?)(?P<edited>, edited by hand)? -->"
)
MARKER_AREA = 500
# XML does not allow these characters at all, not even escaped.
FORBIDDEN_IN_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")

MISSING = "missing"
OURS = "ours"
FOREIGN = "foreign"


@dataclass(frozen=True)
class NfoState:
    # MISSING, OURS or FOREIGN
    owner: str
    model: str = ""
    # The user has changed our text on the admin page: it is not written over
    is_edited: bool = False


@dataclass
class NfoData:
    description: Description
    recorded_on: str = ""
    studio: str = ""
    collection: str = ""


def nfo_path(video: Path) -> Path:
    return sidecar(video, ".nfo")


def read_state(path: Path) -> NfoState:
    try:
        beginning = path.read_text(encoding="utf-8", errors="replace")[:MARKER_AREA]
    except FileNotFoundError:
        return NfoState(MISSING)
    except OSError:
        # It exists but cannot be read: better not to touch it.
        return NfoState(FOREIGN)
    match = MARKER.search(beginning)
    if match is None:
        return NfoState(FOREIGN)
    return NfoState(OURS, match["model"], match["edited"] is not None)


def read_plot(path: Path) -> str:
    return read_field(path, "plot")


def read_field(path: Path, name: str) -> str:
    try:
        root = ElementTree.fromstring(path.read_text(encoding="utf-8", errors="replace").encode())
    except (OSError, ElementTree.ParseError):
        return ""
    return (root.findtext(name) or "").strip()


def read_description(path: Path) -> Description:
    """The texts of an NFO, also of one made by somebody else."""
    try:
        root = ElementTree.fromstring(path.read_text(encoding="utf-8", errors="replace").encode())
    except (OSError, ElementTree.ParseError):
        return Description()
    return Description(
        title=(root.findtext("title") or "").strip(),
        tagline=(root.findtext("tagline") or "").strip(),
        plot=(root.findtext("plot") or "").strip(),
        genres=[item.text for item in root.findall("genre") if item.text],
        tags=[item.text for item in root.findall("tag") if item.text],
    )


def edit_nfo(path: Path, description: Description) -> None:
    """Puts the texts of the user into our NFO. Everything else in the file stays."""
    state = read_state(path)
    if state.owner != OURS:
        raise OSError(Text("This NFO was made by another program, it is not changed here"))
    root = ElementTree.fromstring(path.read_text(encoding="utf-8").encode())
    for name in ("title", "plot", "tagline", "genre", "tag"):
        for item in root.findall(name):
            root.remove(item)
    add_description(root, description)
    write_file(path, finish(root, state.model, is_edited=True))


def movie_nfo(data: NfoData) -> str:
    root = ElementTree.Element("movie")
    add_description(root, data.description)
    add_date(root, "premiered", data.recorded_on)
    add_text(root, "studio", data.studio)
    if data.collection:
        collection = ElementTree.SubElement(root, "set")
        add_text(collection, "name", data.collection)
    return finish(root, data.description.model)


def episode_nfo(data: NfoData, episode: Episode) -> str:
    root = ElementTree.Element("episodedetails")
    add_description(root, data.description)
    add_text(root, "showtitle", episode.show)
    add_text(root, "season", str(episode.season))
    add_text(root, "episode", str(episode.number))
    if episode.last_number > episode.number:
        add_text(root, "episodenumberend", str(episode.last_number))
    add_date(root, "aired", data.recorded_on)
    add_text(root, "studio", data.studio)
    return finish(root, data.description.model)


def show_nfo(description: Description) -> str:
    root = ElementTree.Element("tvshow")
    add_description(root, description)
    return finish(root, description.model)


def season_nfo(description: Description, season: int) -> str:
    root = ElementTree.Element("season")
    add_description(root, description)
    add_text(root, "seasonnumber", str(season))
    return finish(root, description.model)


def add_description(root: ElementTree.Element, description: Description) -> None:
    add_text(root, "title", description.title)
    add_text(root, "plot", description.plot)
    add_text(root, "tagline", description.tagline)
    for genre in description.genres:
        add_text(root, "genre", genre)
    for tag in description.tags:
        add_text(root, "tag", tag)


def add_date(root: ElementTree.Element, name: str, date: str) -> None:
    if date:
        add_text(root, name, date)
        add_text(root, "year", date[:4])


def add_text(parent: ElementTree.Element, name: str, text: str) -> None:
    if text:
        ElementTree.SubElement(parent, name).text = FORBIDDEN_IN_XML.sub("", text)


def finish(root: ElementTree.Element, model: str, is_edited: bool = False) -> str:
    ElementTree.indent(root)
    # Two dashes in a row would end the comment.
    safe_model = model.replace("--", "-") or "unknown"
    mark = ", edited by hand" if is_edited else ""
    lines = [
        '<?xml version="1.0" encoding="utf-8" standalone="yes"?>',
        f"<!-- jellyfin-vision-tagger v{NFO_VERSION} model: {safe_model}{mark} -->",
        ElementTree.tostring(root, encoding="unicode"),
    ]
    return "\n".join(lines) + "\n"


def write_file(path: Path, text: str) -> None:
    """Writes through a temporary file, so that a crash cannot leave half an NFO."""
    draft = path.with_name(f".{path.name}.tmp")
    draft.write_text(text, encoding="utf-8")
    draft.replace(path)
