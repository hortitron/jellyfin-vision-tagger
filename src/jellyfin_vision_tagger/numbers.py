"""Writes the number of every frame above its picture, only on the copies that the model gets.

Without a visible number a model has to count the pictures itself, and its notes slide to the neighbouring frames.
"""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .media import Frame

# Height of the strip, as a part of the width of the frame
STRIP_SHARE = 0.05
SMALLEST_STRIP = 24


def number_frames(frames: list[Frame]) -> list[Path]:
    """The copies lie next to the frames, in the same temporary folder."""
    copies = []
    for number, frame in enumerate(frames):
        copy = frame.path.with_name(f"numbered-{number}.jpg")
        save_with_number(frame.path, number, copy)
        copies.append(copy)
    return copies


def save_with_number(picture: Path, number: int, target: Path) -> None:
    with Image.open(picture) as opened:
        frame = opened.convert("RGB")
    strip = max(round(frame.width * STRIP_SHARE), SMALLEST_STRIP)

    # The strip is above the picture: a number inside could hide a face or a subtitle.
    sheet = Image.new("RGB", (frame.width, frame.height + strip), "white")
    sheet.paste(frame, (0, strip))
    font = ImageFont.load_default(size=round(strip * 0.75))
    middle = (frame.width / 2, strip / 2)
    ImageDraw.Draw(sheet).text(middle, f"Frame {number}", fill="black", font=font, anchor="mm")
    sheet.save(target, quality=90)
