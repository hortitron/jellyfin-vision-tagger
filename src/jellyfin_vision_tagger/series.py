"""Files of a whole series: tvshow.nfo, season.nfo and posters. They are made from finished episodes."""

from dataclasses import dataclass
from pathlib import Path

from .artwork import copy_picture, write_series_poster
from .describe import Describer, Description
from .library import Episode, find_episode, find_videos, sidecar
from .nfo import FOREIGN, nfo_path, read_field, read_plot, read_state, season_nfo, show_nfo, write_file

# Enough for the model to understand a series, and it still fits into the context.
MOST_EPISODES = 30
LONGEST_PLOT = 400


@dataclass(frozen=True)
class FinishedEpisode:
    video: Path
    episode: Episode
    title: str
    plot: str


def update_series(show_folder: Path, describer: Describer, write_pictures: bool) -> list[Path]:
    """Rewrites our files of the series. Files made by somebody else stay as they are. Returns written files."""
    finished = find_finished_episodes(show_folder)
    if not finished:
        return []
    show = finished[0].episode.show
    written = []

    # Step 1. The series itself.
    show_file = show_folder / "tvshow.nfo"
    show_description = None
    if read_state(show_file).owner != FOREIGN:
        show_description = describer.describe_series(show, "", list_episodes(finished))
        show_description.title = show
        write_file(show_file, show_nfo(show_description))
        written.append(show_file)
    if write_pictures:
        written += write_posters(show_folder, finished, with_backdrop=True)

    # Step 2. Every season that has a folder of its own.
    seasons = group_by_season_folder(finished)
    for season_folder, episodes in seasons.items():
        season_file = season_folder / "season.nfo"
        if read_state(season_file).owner != FOREIGN:
            is_only_season = len(seasons) == 1 and show_description is not None
            description = show_description if is_only_season else describe_season(show, episodes, describer)
            write_file(season_file, season_nfo(without_title(description), episodes[0].episode.season))
            written.append(season_file)
        if write_pictures:
            written += write_posters(season_folder, episodes, with_backdrop=False)
    return written


def find_finished_episodes(show_folder: Path) -> list[FinishedEpisode]:
    finished = []
    for video in find_videos(show_folder):
        episode = find_episode(video)
        if episode is None or episode.show_folder != show_folder:
            continue
        plot = read_plot(nfo_path(video))
        if plot:
            title = read_field(nfo_path(video), "title")
            finished.append(FinishedEpisode(video=video, episode=episode, title=title, plot=plot))
    return sorted(finished, key=episode_order)


def episode_order(finished: FinishedEpisode) -> tuple[int, int]:
    return finished.episode.season, finished.episode.number


def group_by_season_folder(finished: list[FinishedEpisode]) -> dict[Path, list[FinishedEpisode]]:
    seasons: dict[Path, list[FinishedEpisode]] = {}
    for item in finished:
        if item.episode.season_folder:
            seasons.setdefault(item.episode.season_folder, []).append(item)
    return seasons


def describe_season(show: str, episodes: list[FinishedEpisode], describer: Describer) -> Description:
    season_note = f", season {episodes[0].episode.season}"
    return describer.describe_series(show, season_note, list_episodes(episodes))


def list_episodes(episodes: list[FinishedEpisode]) -> str:
    lines = []
    for item in episodes[:MOST_EPISODES]:
        lines.append(f"{item.episode.code} {item.title}: {item.plot[:LONGEST_PLOT]}")
    return "\n".join(lines)


def without_title(description: Description) -> Description:
    """Jellyfin names a season itself ("Season 1") when the file gives no title."""
    return Description(
        tagline=description.tagline,
        plot=description.plot,
        genres=description.genres,
        tags=description.tags,
        model=description.model,
    )


def write_posters(folder: Path, episodes: list[FinishedEpisode], with_backdrop: bool) -> list[Path]:
    thumbs = []
    for item in episodes:
        thumb = sidecar(item.video, "-thumb.jpg")
        if thumb.exists():
            thumbs.append(thumb)
    if not thumbs:
        return []

    written = [write_series_poster(thumbs, folder / "poster.jpg")]
    if with_backdrop:
        written.append(copy_picture(thumbs[-1], folder / "backdrop.jpg"))
    return [path for path in written if path]
