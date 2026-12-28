"""What is known about a video before the model looks at it: names, folders, date, page text, earlier episode."""

import json
import re
from pathlib import Path

from .config import Config
from .describe import clock
from .library import Episode, clean_name, folder_names_above, previous_episode, sidecar
from .lookup import Found
from .media import MediaInfo
from .nfo import nfo_path, read_plot

LONGEST_SITE_TEXT = 1500


def read_site_info(video: Path) -> dict:
    """<name>.info.json, which yt-dlp leaves next to a downloaded video."""
    try:
        info = json.loads(sidecar(video, ".info.json").read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return {}
    return info if isinstance(info, dict) else {}


def recording_date(info: MediaInfo, site_info: dict) -> str:
    upload_date = str(site_info.get("upload_date") or "")
    if re.fullmatch(r"\d{8}", upload_date):
        return f"{upload_date[:4]}-{upload_date[4:6]}-{upload_date[6:]}"
    return info.recorded_on


def collect_facts(
    video: Path,
    root: Path,
    info: MediaInfo,
    episode: Episode | None,
    site_info: dict,
    transcript: str,
    outside_info: str,
    config: Config,
) -> dict[str, str]:
    """Values for the placeholders of the prompts. An unknown fact is an empty text or "unknown"."""
    folders = folder_names_above(video, root) if config.output.use_folder_names else []
    return {
        "file_name": known_title(video, episode) or "no title in the file name",
        "folders": " / ".join(folders) or "unknown",
        "duration": clock(info.duration),
        "recorded_on": recording_date(info, site_info) or "unknown",
        "episode_context": describe_episode(video, episode),
        "source_info": describe_source(site_info),
        "transcript": describe_speech(transcript),
        "outside_info": outside_info,
    }


def known_title(video: Path, episode: Episode | None) -> str:
    """The file name of an episode holds the name of the series, that is not a title."""
    if episode:
        return episode.title
    return clean_name(video.stem) or video.stem


def search_words(video: Path, episode: Episode | None) -> str:
    return episode.show if episode else clean_name(video.stem)


def describe_found(found: Found | None) -> str:
    if found is None:
        return ""
    beginning = f'{found.source} has a text about "{found.title}". It may be about something else:'
    return f"{beginning} use it only where it agrees with the frames, and never copy sentences.\n{found.text}"


def describe_speech(transcript: str) -> str:
    if not transcript:
        return ""
    return f"Words said around the frames, with the time (recognised automatically, may have mistakes):\n{transcript}"


def describe_episode(video: Path, episode: Episode | None) -> str:
    if episode is None:
        return ""
    lines = [f'This is episode {episode.code} of "{episode.show}".']
    if episode.title:
        lines.append(f"Title of the episode: {episode.title}")
    else:
        lines.append("The episode has no title yet: name it after its main event, not after the series.")
    earlier = previous_episode(video, episode)
    earlier_plot = read_plot(nfo_path(earlier)) if earlier else ""
    if earlier_plot:
        lines.append(f"What happened in the previous episode (do not retell it): {earlier_plot}")
    return "\n".join(lines)


def describe_source(site_info: dict) -> str:
    description = re.sub(r"https?://\S+", " ", str(site_info.get("description") or ""))
    description = re.sub(r"\s+", " ", description).strip()[:LONGEST_SITE_TEXT]
    known = {
        "Title": site_info.get("title"),
        "Channel": site_info.get("uploader") or site_info.get("channel"),
        "Description": description,
    }
    lines = [f"{name}: {value}" for name, value in known.items() if value]
    if not lines:
        return ""
    return "\n".join(["From the page it was downloaded from (may be inaccurate):", *lines])
