"""The model gets numbered copies, the frames themselves stay clean."""

from PIL import Image, ImageChops

from jellyfin_vision_tagger.media import Frame
from jellyfin_vision_tagger.numbers import number_frames


def test_number_is_above_the_picture_and_the_frame_is_untouched(tmp_path):
    frames = []
    for name in ("a", "b"):
        path = tmp_path / f"{name}.jpg"
        Image.new("RGB", (1280, 720), "blue").save(path)
        frames.append(Frame(path, 1.0))
    before = frames[0].path.read_bytes()

    first, second = [Image.open(path).convert("RGB") for path in number_frames(frames)]

    assert frames[0].path.read_bytes() == before
    assert first.size == (1280, 784)
    red, green, blue = first.getpixel((640, 400))
    assert blue > 240 and red < 15 and green < 15
    # Only the strips differ: 0 and 1
    changed = ImageChops.difference(first, second).point(lambda value: 255 if value > 60 else 0).getbbox()
    assert changed is not None
    assert changed[3] <= 64


def test_small_and_narrow_frames_can_be_numbered(tmp_path):
    path = tmp_path / "small.png"
    Image.new("L", (160, 284)).save(path)

    copies = number_frames([Frame(path, 0.0)] * 12)

    assert Image.open(copies[11]).size == (160, 308)
