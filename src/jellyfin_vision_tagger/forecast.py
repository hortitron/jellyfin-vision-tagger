"""How long the work will take with the current settings."""

from dataclasses import dataclass

from .config import PRESETS, Config
from .store import Store
from .text import Text

# The second pass has no images, so it adds much less than the first one costs.
SECOND_PASS_SHARE = 0.4
# A request has a fixed part (text, loading), equal to about this many frames.
FIXED_FRAMES = 4
# Vision models enlarge smaller frames to about this width, so only a wider one takes more time.
WIDTH_OF_THE_MODEL = 1280


@dataclass(frozen=True)
class Forecast:
    # 1.0 is as long as the "normal" preset
    compared_to_normal: float
    # None until this model has finished at least one video
    seconds_per_video: float | None


def make_forecast(config: Config, store: Store) -> Forecast:
    frames = config.frames
    normal = PRESETS["normal"]
    normal_effort = effort(normal.frames, normal.width, normal.two_pass)
    ratio = effort(frames.count, frames.width, frames.two_pass) / normal_effort

    measured = store.seconds_per_frame(config.ollama.vision_model, frames.two_pass)
    seconds = measured * frames.count if measured else None
    return Forecast(compared_to_normal=ratio, seconds_per_video=seconds)


def effort(frame_count: int, width: int, two_pass: bool) -> float:
    """Work of the model in units of one usual frame."""
    one_frame = max(1.0, (width / WIDTH_OF_THE_MODEL) ** 2)
    work = FIXED_FRAMES + frame_count * one_frame
    return work * (1 + SECOND_PASS_SHARE) if two_pass else work


def readable_time(seconds: float) -> str:
    if seconds < 90:
        return Text("{number} s", number=round(seconds))
    minutes = round(seconds / 60)
    if minutes < 90:
        return Text("{number} min", number=minutes)
    return Text("{hours} h {minutes} min", hours=minutes // 60, minutes=minutes % 60)
