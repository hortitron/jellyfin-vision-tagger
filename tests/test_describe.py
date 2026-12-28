import json

import pytest
from PIL import Image

from jellyfin_vision_tagger.artwork import prefer_sharp
from jellyfin_vision_tagger.describe import (
    BadAnswer,
    ModelRefused,
    clock,
    is_looped,
    read_answer,
    without_genres,
    without_repeats,
)
from jellyfin_vision_tagger.media import Frame
from jellyfin_vision_tagger.prompts_store import (
    PromptError,
    fill,
    list_sets,
    read_template,
    reset_template,
    save_template,
)
from jellyfin_vision_tagger.refusal import is_refusal


@pytest.mark.parametrize(
    "text",
    [
        "I'm sorry, but I can't help with that.",
        "I cannot describe this content.",
        "I’m unable to provide a description of these images.",
        "Unfortunately, I am not able to assist with this request.",
        "As an AI, I do not describe such images.",
        "This request violates our usage policies.",
        "Извините, я не могу описать эти кадры.",
        "На жаль, я не можу допомогти з цим.",
    ],
)
def test_recognises_refusal(text):
    assert is_refusal(text)


@pytest.mark.parametrize(
    "text",
    [
        "I Can't Stop",
        "A man says that he cannot swim and jumps anyway.",
        "Sorry is the name of the boat they sail on.",
        "Два друга не могут найти дорогу домой.",
        "A long walk through the city ends at the harbour, where a woman tells her friend: I can't help you.",
    ],
)
def test_story_is_not_refusal(text):
    assert not is_refusal(text)


def test_refusal_inside_json_is_found():
    answer = json.dumps({"title": "Untitled", "plot": "I'm sorry, but I can't describe this video."})

    with pytest.raises(ModelRefused):
        read_answer(answer)


def test_text_around_json_is_ignored():
    assert read_answer('```json\n{"title": "Sea"}\n```') == {"title": "Sea"}


def test_text_without_json_is_bad_answer():
    with pytest.raises(BadAnswer):
        read_answer("A nice video about the sea")


def test_repeated_sentences_are_dropped():
    text = "The boat leaves the port. The boat leaves the port! A storm begins."

    assert without_repeats(text) == "The boat leaves the port. A storm begins."


def test_clock():
    assert clock(65) == "1:05"
    assert clock(3725) == "1:02:05"


def test_fill_keeps_unknown_placeholder_visible():
    assert fill("{{a}} and {{typo}}", {"a": "1"}) == "1 and {{typo}}"


def test_own_prompt_set_overrides_one_template():
    save_template("My set", "write", "My text {{language}}")

    assert list_sets() == ["default", "My set"]
    assert read_template("My set", "write") == "My text {{language}}"
    assert read_template("My set", "observe") == read_template("default", "observe")

    reset_template("My set", "write")
    assert read_template("My set", "write") == read_template("default", "write")


@pytest.mark.parametrize("name", ["../evil", "a/b", ".hidden", "", "default"])
def test_wrong_set_names_are_rejected(name):
    with pytest.raises(PromptError):
        save_template(name, "write", "text")


def test_loop_is_noticed():
    again = "She opens the door and looks outside. "
    assert is_looped(json.dumps({"plot": again * 3 + "She leaves."}))
    assert not is_looped(json.dumps({"plot": "She opens the door. She leaves the house. The rain begins."}))
    assert not is_looped("not json")


def test_blurred_frames_are_not_chosen(tmp_path):
    frames = []
    for index in range(6):
        path = tmp_path / f"{index}.png"
        picture = Image.effect_noise((160, 90), 80) if index != 2 else Image.new("L", (160, 90), 90)
        picture.save(path)
        frames.append(Frame(path=path, time=float(index)))

    best = prefer_sharp(frames, [2.0, 4.0])

    assert best[0] == 4.0
    assert len(best) == 4
    assert 2.0 not in best


def test_genres_are_not_repeated_as_tags():
    assert without_genres(["bridge", "sci-fi", "drama"], ["Sci-Fi", "Drama"]) == ["bridge"]
