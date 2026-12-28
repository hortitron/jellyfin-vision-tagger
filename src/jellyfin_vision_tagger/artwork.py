"""Pictures next to the video and covers of folders.

Our pictures carry a comment inside the JPEG file. A picture without it belongs to
somebody else and is never overwritten or deleted, even after a move to another disk.
"""

import re
import tempfile
from pathlib import Path

from PIL import Image, ImageFilter, ImageStat

from .library import find_episode, is_hidden, is_video, sidecar
from .media import Frame, save_frame

COMMENT = b"jellyfin-vision-tagger"
PICTURE_WIDTH = 1280
TILE_WIDTH = 640
TILE_HEIGHT = 360
COVER_TILES = 4
JPEG_QUALITY = 88
# A frame with less than this share of the usual detail is blurred, dark or empty.
SHARP_ENOUGH = 0.5
FOLDER_COVER = "folder.jpg"
BACKDROP = re.compile(r"-backdrop\d*$")


def prefer_sharp(frames: list[Frame], chosen_times: list[float]) -> list[float]:
    """The choice of the model without blurred frames, filled up with the sharpest of the others."""
    if not frames:
        return []
    sharpness = {frame.time: measure_sharpness(frame.path) for frame in frames}
    usual = sorted(sharpness.values())[len(frames) // 2]
    sharpest_first = sorted(sharpness, key=sharpness.get, reverse=True)

    best = []
    for time in [*chosen_times, *sharpest_first]:
        if time not in best and sharpness[time] >= usual * SHARP_ENOUGH:
            best.append(time)
    return best[:COVER_TILES]


def measure_sharpness(path: Path) -> float:
    """How different the edges are: close to zero for a blurred, dark or one-coloured picture."""
    with Image.open(path) as image:
        small = image.convert("L")
    small.thumbnail((320, 320))
    edges = small.filter(ImageFilter.FIND_EDGES)
    # The filter draws a false edge around the whole picture.
    edges = edges.crop((1, 1, edges.width - 1, edges.height - 1))
    return ImageStat.Stat(edges).var[0]


def write_video_pictures(video: Path, best_times: list[float], is_episode: bool) -> list[Path]:
    """Poster is the best frame, thumb is four frames together, backdrops are the best frames.

    An episode gets one picture, <name>-thumb.jpg: this is the one Jellyfin shows for episodes.
    """
    with tempfile.TemporaryDirectory(prefix="jvt_") as folder:
        # The model saw small frames, so the best ones are taken again in a good size.
        frames = []
        for index, time in enumerate(best_times[:COVER_TILES]):
            path = Path(folder) / f"best_{index}.jpg"
            if save_frame(video, time, PICTURE_WIDTH, path):
                frames.append(path)
        if not frames:
            return []

        if is_episode:
            return keep_written([copy_picture(frames[0], sidecar(video, "-thumb.jpg"))])

        remove_extra_backdrops(video, len(frames))
        written = [copy_picture(frames[0], sidecar(video, "-poster.jpg"))]
        written.append(save_collage(frames, sidecar(video, "-thumb.jpg")))
        for index, frame in enumerate(frames):
            written.append(copy_picture(frame, sidecar(video, f"-backdrop{index or ''}.jpg")))
        return keep_written(written)


def keep_written(paths: list[Path | None]) -> list[Path]:
    return [path for path in paths if path is not None]


def pictures_of(video: Path) -> list[Path]:
    """Pictures next to the video that this program made."""
    candidates = [sidecar(video, "-poster.jpg"), sidecar(video, "-thumb.jpg"), *backdrops_of(video)]
    return [path for path in candidates if is_ours(path)]


def backdrops_of(video: Path) -> list[Path]:
    backdrops = []
    for path in video.parent.iterdir():
        is_backdrop = path.suffix == ".jpg" and BACKDROP.search(path.stem)
        if is_backdrop and BACKDROP.sub("", path.stem) == video.stem:
            backdrops.append(path)
    return sorted(backdrops)


def remove_extra_backdrops(video: Path, needed: int) -> None:
    """The new run may have fewer backdrops than the last one."""
    needed_names = {sidecar(video, f"-backdrop{index or ''}.jpg").name for index in range(needed)}
    for path in backdrops_of(video):
        if path.name not in needed_names and is_ours(path):
            path.unlink()


def write_folder_covers(root: Path) -> list[Path]:
    """folder.jpg from the posters of the newest videos, for the root and every folder below it.

    Skipped: folders of series (they have their own poster) and folders with a single video,
    because Jellyfin would show folder.jpg as the poster of that video.
    """
    folders = [root]
    for path in root.rglob("*"):
        if path.is_dir() and not is_hidden(path, root):
            folders.append(path)

    written = []
    for folder in folders:
        videos = videos_for_cover(folder)
        posters = newest_posters(videos)
        if len(videos) > 1 and posters:
            cover = save_collage(posters, folder / FOLDER_COVER)
            if cover:
                written.append(cover)
    return written


def videos_for_cover(folder: Path) -> list[Path]:
    """Videos of the folder itself, or of the folders below when it has none. Episodes do not count."""
    own_videos = [path for path in folder.iterdir() if is_video(path)]
    if not own_videos:
        for path in folder.rglob("*"):
            if is_video(path) and not is_hidden(path, folder):
                own_videos.append(path)
    return [video for video in own_videos if find_episode(video) is None]


def newest_posters(videos: list[Path]) -> list[Path]:
    posters = []
    for video in sorted(videos, key=changed_at, reverse=True):
        poster = sidecar(video, "-poster.jpg")
        if poster.exists():
            posters.append(poster)
        if len(posters) == COVER_TILES:
            break
    return posters


def changed_at(path: Path) -> float:
    return path.stat().st_mtime


def write_series_poster(pictures: list[Path], target: Path) -> Path | None:
    """A 2:3 poster cut from the middle of the first readable picture."""
    if not may_write(target):
        return None
    for picture in pictures:
        with Image.open(picture) as image:
            poster_width = min(image.width, round(image.height * 2 / 3))
            left = (image.width - poster_width) // 2
            poster = image.convert("RGB").crop((left, 0, left + poster_width, image.height))
        return save_picture(poster, target)
    return None


def copy_picture(source: Path, target: Path) -> Path | None:
    if not may_write(target):
        return None
    with Image.open(source) as image:
        return save_picture(image.convert("RGB"), target)


def save_collage(pictures: list[Path], target: Path, note: str = "") -> Path | None:
    """Two by two. With fewer pictures they repeat."""
    if not may_write(target):
        return None
    canvas = Image.new("RGB", (TILE_WIDTH * 2, TILE_HEIGHT * 2), "black")
    for index in range(COVER_TILES):
        with Image.open(pictures[index % len(pictures)]) as image:
            tile = image.convert("RGB")
        tile.thumbnail((TILE_WIDTH, TILE_HEIGHT))
        column = index % 2
        row = index // 2
        left = column * TILE_WIDTH + (TILE_WIDTH - tile.width) // 2
        top = row * TILE_HEIGHT + (TILE_HEIGHT - tile.height) // 2
        canvas.paste(tile, (left, top))
    return save_picture(canvas, target, note)


def save_picture(image: Image.Image, target: Path, note: str = "") -> Path:
    comment = COMMENT + (f" {note}".encode() if note else b"")
    draft = target.with_name(f".{target.name}.tmp")
    image.save(draft, "JPEG", quality=JPEG_QUALITY, comment=comment)
    draft.replace(target)
    return target


def may_write(target: Path) -> bool:
    return not target.exists() or is_ours(target)


def is_ours(path: Path) -> bool:
    return read_comment(path).startswith(COMMENT)


def read_comment(path: Path) -> bytes:
    try:
        with Image.open(path) as image:
            comment = image.info.get("comment", b"")
    except OSError:
        return b""
    return comment if isinstance(comment, bytes) else str(comment).encode()
