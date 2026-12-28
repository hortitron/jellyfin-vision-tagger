"""Reads videos with ffprobe and ffmpeg: length, recording date, frames."""

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from . import stopping
from .config import FrameSettings
from .text import Text

PROBE_TIMEOUT = 60
FRAME_TIMEOUT = 120
SCENE_TIMEOUT = 1800
# Scene search looks at key frames only, so neighbours differ more than in a normal scan.
SCENE_THRESHOLD = 0.25
# With a dense start this share of the frames comes from this share of the video.
DENSE_FRAMES = 1 / 3
DENSE_PART = 1 / 4
FEWEST_FOR_DENSE_START = 6
SCENE_LINE = re.compile(r"pts_time:(?P<time>[\d.]+)")
SCORE_LINE = re.compile(r"scene_score=(?P<score>[\d.]+)")

# Places looked at in a file to see whether it is complete
SAMPLES = 40
SAMPLE_SIZE = 16 * 1024
SMALLEST_CHECKED_FILE = 4 * 1024 * 1024


class MediaError(Exception):
    """The video cannot be read."""


@dataclass(frozen=True)
class MediaInfo:
    duration: float
    # "2024-07-15", empty when the file does not know its date
    recorded_on: str
    has_audio: bool


@dataclass(frozen=True)
class Frame:
    path: Path
    time: float


@dataclass(frozen=True)
class SceneChange:
    time: float
    score: float


def read_info(video: Path) -> MediaInfo:
    if is_incomplete(video):
        raise MediaError(Text("The file is not complete yet: it is still being downloaded or copied"))
    command = ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(video)]
    result = run_tool(command, PROBE_TIMEOUT)
    if result.returncode != 0:
        raise MediaError(Text("This file cannot be read: {reason}", reason=last_line(result.stderr)))

    data = json.loads(result.stdout)
    file_format = data.get("format", {})
    duration = float(file_format.get("duration") or 0)
    if duration <= 0:
        raise MediaError(Text("The length of the video is unknown"))

    created = file_format.get("tags", {}).get("creation_time", "")
    if "matroska" in file_format.get("format_name", ""):
        # Cameras do not write MKV files. This is the day of a conversion, not of the recording.
        created = ""
    # Cameras without a clock write 1904 or 1970: that is not a real date.
    is_real_date = re.match(r"(199|20\d)\d-\d\d-\d\d", created) is not None
    has_audio = any(stream.get("codec_type") == "audio" for stream in data.get("streams", []))
    return MediaInfo(duration=duration, recorded_on=created[:10] if is_real_date else "", has_audio=has_audio)


def extract_frames(video: Path, info: MediaInfo, settings: FrameSettings, folder: Path) -> list[Frame]:
    """Takes frames in time order. A frame that cannot be decoded is skipped."""
    frames = []
    for index, time in enumerate(choose_times(video, info.duration, settings)):
        path = folder / f"frame_{index:02d}.jpg"
        if save_frame(video, time, settings.width, path):
            frames.append(Frame(path=path, time=time))
    if not frames:
        raise MediaError(Text("Not a single frame could be taken"))
    return frames


def choose_times(video: Path, duration: float, settings: FrameSettings) -> list[float]:
    start = duration * settings.skip_start_percent / 100
    end = duration * (1 - settings.skip_end_percent / 100)
    if end <= start:
        start = 0.0
        end = duration

    changes = []
    if settings.method == "scenes":
        changes = find_scene_changes(video)
    return place_frames(start, end, settings.count, settings.dense_start, changes)


def place_frames(start: float, end: float, count: int, dense_start: bool, changes: list[SceneChange]) -> list[float]:
    if not dense_start or count < FEWEST_FOR_DENSE_START:
        return spread_times(start, end, count, changes)
    dense_count = round(count * DENSE_FRAMES)
    border = start + (end - start) * DENSE_PART
    beginning = spread_times(start, border, dense_count, changes)
    rest = spread_times(border, end, count - dense_count, changes)
    return beginning + rest


def spread_times(start: float, end: float, count: int, changes: list[SceneChange]) -> list[float]:
    """Splits the video into equal parts and takes one moment from each.

    With scene changes it is the strongest change of the part, otherwise the middle.
    So a restless opening cannot take all the frames.
    """
    part_length = (end - start) / count
    times = []
    for index in range(count):
        part_start = start + index * part_length
        part_end = part_start + part_length
        strongest = None
        for change in changes:
            is_inside = part_start <= change.time < part_end
            if is_inside and (strongest is None or change.score > strongest.score):
                strongest = change
        times.append(strongest.time if strongest else (part_start + part_end) / 2)
    return times


def find_scene_changes(video: Path) -> list[SceneChange]:
    filters = f"scale=320:-2,select='gt(scene,{SCENE_THRESHOLD})',metadata=print:file=-"
    command = ["ffmpeg", "-v", "error", "-skip_frame", "nokey", "-i", str(video)]
    command += ["-an", "-sn", "-vf", filters, "-fps_mode", "passthrough", "-f", "null", "-"]
    result = run_tool(command, SCENE_TIMEOUT)

    changes = []
    time = None
    for line in result.stdout.splitlines():
        time_match = SCENE_LINE.search(line)
        if time_match:
            time = float(time_match["time"])
        score_match = SCORE_LINE.search(line)
        if score_match and time is not None:
            changes.append(SceneChange(time=time, score=float(score_match["score"])))
    return changes


def save_frame(video: Path, time: float, width: int, target: Path) -> bool:
    # min() keeps small videos at their own size
    # Old recordings have pixels that are not square. Without the first step everything looks squashed.
    scale = f"scale='trunc(iw*sar)':ih,setsar=1,scale='min({width},iw)':-2"
    command = ["ffmpeg", "-v", "error", "-y", "-ss", f"{time:.2f}", "-i", str(video)]
    command += ["-frames:v", "1", "-vf", scale, "-q:v", "3", str(target)]
    try:
        run_tool(command, FRAME_TIMEOUT)
    except MediaError:
        return False
    return target.exists() and target.stat().st_size > 0


def run_tool(command: list[str], timeout: int) -> subprocess.CompletedProcess:
    stopping.check()
    try:
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
        )
    except FileNotFoundError as error:
        raise MediaError(Text("{program} is not installed", program=command[0])) from error
    stopping.on_stop(process.kill)
    try:
        output, errors = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired as error:
        process.kill()
        process.communicate()
        raise MediaError(Text("{program} did not finish in time", program=command[0])) from error
    return subprocess.CompletedProcess(command, process.returncode, output, errors)


def last_line(text: str) -> str:
    lines = text.strip().splitlines()
    return lines[-1] if lines else "no details"


def is_incomplete(video: Path) -> bool:
    """A download that goes on has its full size at once, but holes of zeros inside.

    ffmpeg jumps over the holes and shows the same frame again and again, so the description would be wrong.
    """
    size = video.stat().st_size
    if size < SMALLEST_CHECKED_FILE:
        return False
    holes = 0
    with video.open("rb") as file:
        for index in range(SAMPLES):
            file.seek((size - SAMPLE_SIZE) * index // (SAMPLES - 1))
            if not any(file.read(SAMPLE_SIZE)):
                holes += 1
    # A finished file may have one empty place, for example reserved for the index.
    return holes > 1
