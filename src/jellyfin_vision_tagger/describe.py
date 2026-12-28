"""Turns frames into a description with a model in Ollama.

One pass:   frames -> description.
Two passes: frames -> notes (vision model), notes -> description (writer model).
"""

import difflib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field

from . import prompts_store
from .artwork import prefer_sharp
from .config import Config
from .media import Frame
from .numbers import number_frames
from .ollama import Answer, Ollama, OutOfMemory
from .refusal import is_refusal
from .steps import Steps
from .text import Text

FEWEST_FRAMES = 4
LOOKING = "The model is looking"
FIRST_PASS = "First pass: the model looks at the frames"
SECOND_PASS = "Second pass: the model writes the text"
DESCRIPTION_LIMIT = 2500
NOTES_LIMIT = 5000
USUAL_PENALTY = 1.1
STRONGER_PENALTY = 1.3
# Two repeated sentences in one plot mean that the model went round in circles.
REPEATS_OF_A_LOOP = 2
# Two sentences that are this similar say the same thing.
SAME_SENTENCE = 0.88
# "0-2: two people meet", "Frame 3: ..."
SCENE_NOTE = re.compile(r"^\W*(?:frames?\s*)?(?P<first>\d+)(?:\s*(?:-|to)\s*\d+)?\s*[:.)]\s*(?P<text>.+)", re.I)

TEXT = {"type": "string"}
FRAME_NUMBERS = {"type": "array", "items": {"type": "integer"}, "maxItems": 4}


def object_schema(properties: dict) -> dict:
    return {"type": "object", "properties": properties, "required": list(properties)}


def text_list(longest: int) -> dict:
    # A limit keeps the model from writing an endless list.
    return {"type": "array", "items": TEXT, "maxItems": longest}


STORY_FIELDS = {"title": TEXT, "tagline": TEXT, "plot": TEXT, "genres": text_list(3), "tags": text_list(15)}
ONE_PASS_SCHEMA = object_schema(
    {"people": text_list(12), "scenes": text_list(8), **STORY_FIELDS, "best_frames": FRAME_NUMBERS}
)
WRITE_SCHEMA = object_schema(STORY_FIELDS)
SERIES_SCHEMA = object_schema({"tagline": TEXT, "plot": TEXT, "genres": text_list(3), "tags": text_list(10)})
PERSON = object_schema({"label": TEXT, "description": TEXT})
FRAME_NOTE = object_schema(
    {"number": {"type": "integer"}, "who": text_list(12), "place": TEXT, "action": TEXT, "change": TEXT, "text": TEXT}
)
OBSERVE_SCHEMA = object_schema(
    {
        "people": {"type": "array", "items": PERSON, "maxItems": 12},
        "frames": {"type": "array", "items": FRAME_NOTE, "maxItems": 60},
        "search_words": TEXT,
        "best_frames": FRAME_NUMBERS,
    }
)


class ModelRefused(Exception):
    """The model declined to describe the video."""


class BadAnswer(Exception):
    """The model answered, but the answer cannot be used."""


@dataclass(frozen=True)
class Note:
    """What happens from this moment on."""

    time: float
    text: str


@dataclass(frozen=True)
class Person:
    description: str
    # The first frame with this person, None when the model did not say
    time: float | None = None


@dataclass
class Description:
    title: str = ""
    tagline: str = ""
    plot: str = ""
    genres: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    # Moments of the best frames in seconds, the best one first
    best_times: list[float] = field(default_factory=list)
    model: str = ""
    notes: list[Note] = field(default_factory=list)
    people: list[Person] = field(default_factory=list)
    # Title and origin of an outside text the model has read, may be empty
    source: str = ""


class Describer:
    def __init__(
        self,
        ollama: Ollama,
        config: Config,
        own_texts: dict[str, str] | None = None,
        search: Callable[[str], str] | None = None,
        steps: Steps | None = None,
    ):
        self.ollama = ollama
        self.config = config
        # Finds an outside text by the words the vision model has chosen. None when the search is off.
        self.search = search
        # Texts from the editor that are tried out but not saved yet: template name -> text
        self.own_texts = own_texts or {}
        self.steps = steps or Steps()

    def describe(self, frames: list[Frame], kind: str, facts: dict[str, str]) -> Description:
        """facts are the values for the placeholders that depend on the video."""
        while True:
            try:
                return self._describe_once(frames, kind, facts)
            except OutOfMemory:
                if len(frames) <= FEWEST_FRAMES:
                    raise
                frames = every_second(frames)
                self.steps.note(Text("Not enough memory, trying again with {number} frames", number=len(frames)))

    def describe_series(self, show: str, season_note: str, episodes: str) -> Description:
        model = self._writer_model()
        values = {"show": show, "season_note": season_note, "episodes": episodes}
        answer = self._ask("series", model, "series", [], SERIES_SCHEMA, values)
        return make_description(answer, [], model)

    def _describe_once(self, frames: list[Frame], kind: str, facts: dict[str, str]) -> Description:
        values = {
            **facts,
            "frame_count": str(len(frames)),
            "frame_times": ", ".join(f"{index}: {clock(frame.time)}" for index, frame in enumerate(frames)),
        }
        vision_model = self.config.ollama.vision_model
        if not self.config.frames.two_pass:
            self.steps.begin(LOOKING, vision_model)
            answer = self._ask("one_pass", vision_model, kind, frames, ONE_PASS_SCHEMA, values)
            description = make_description(answer, frames, vision_model)
            description.notes = notes_from_scenes(answer.get("scenes"), frames)
            description.people = [Person(text) for text in clean_list(answer.get("people"))]
            return description

        # Step 1. The vision model writes down what it sees.
        self.steps.begin(FIRST_PASS, vision_model)
        notes = self._ask("observe", vision_model, kind, frames, OBSERVE_SCHEMA, values)

        # Step 2. The writer model turns the notes into a story, it gets no images.
        writer_model = self._writer_model()
        seen = {"people": notes.get("people"), "frames": notes.get("frames")}
        values["observations"] = json.dumps(seen, ensure_ascii=False)
        if self.search and not values.get("outside_info"):
            values["outside_info"] = self.search(clean_text(notes.get("search_words")))
        self.steps.begin(SECOND_PASS, writer_model)
        answer = self._ask("write", writer_model, kind, [], WRITE_SCHEMA, values)
        answer["best_frames"] = notes.get("best_frames")

        models = vision_model if vision_model == writer_model else f"{vision_model} + {writer_model}"
        description = make_description(answer, frames, models)
        description.notes = notes_from_frames(notes.get("frames"), frames)
        description.people = people_from_notes(notes, frames)
        return description

    def _template(self, name: str) -> str:
        if name in self.own_texts:
            return self.own_texts[name]
        return prompts_store.read_template(self.config.output.prompt_set, name)

    def _writer_model(self) -> str:
        return self.config.ollama.writer_model or self.config.ollama.vision_model

    def _ask(
        self, template: str, model: str, kind: str, frames: list[Frame], schema: dict, values: dict[str, str]
    ) -> dict:
        all_values = {
            **values,
            "kind_guide": self._template(f"kinds/{kind}").strip(),
            "language": self.config.output.language,
        }
        prompt = prompts_store.fill(self._template(template), all_values)
        images = number_frames(frames)
        limit = NOTES_LIMIT if template == "observe" else DESCRIPTION_LIMIT

        def ask(repeat_penalty: float) -> Answer:
            context = self.config.ollama.context
            return self.ollama.ask(model, prompt, images, schema, context, limit, repeat_penalty, self.steps.write)

        answer = ask(USUAL_PENALTY)
        if answer.was_cut or is_looped(answer.text):
            # The model repeats itself: ask once more and punish repetition harder.
            self.steps.note(Text("The model repeated itself, asking once more"))
            answer = ask(STRONGER_PENALTY)
        return read_answer(answer.text)


def read_answer(text: str) -> dict:
    """JSON from the answer. A refusal is an error of its own, whether it is plain text or hides in a field."""
    if is_refusal(text):
        raise ModelRefused(text.strip()[:200])

    start = text.find("{")
    end = text.rfind("}")
    try:
        answer = json.loads(text[start : end + 1])
    except ValueError as error:
        raise BadAnswer(Text("The answer of the model cannot be read")) from error
    if not isinstance(answer, dict):
        raise BadAnswer(Text("The answer of the model cannot be read"))

    for value in texts_inside(answer):
        if is_refusal(value):
            raise ModelRefused(value.strip()[:200])
    return answer


def is_looped(text: str) -> bool:
    try:
        plot = clean_text(json.loads(text).get("plot"))
    except (ValueError, AttributeError):
        return False
    said = len(split_sentences(plot))
    kept = len(split_sentences(without_repeats(plot)))
    return said - kept >= REPEATS_OF_A_LOOP


def texts_inside(value) -> list[str]:
    """Every text of the answer, also from nested lists and objects."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        value = list(value.values())
    texts = []
    if isinstance(value, list):
        for item in value:
            texts.extend(texts_inside(item))
    return texts


def make_description(answer: dict, frames: list[Frame], model: str) -> Description:
    plot = without_repeats(clean_text(answer.get("plot")))
    if not plot:
        raise BadAnswer(Text("The model left the description empty"))
    genres = clean_list(answer.get("genres"))
    return Description(
        title=clean_text(answer.get("title")),
        tagline=clean_text(answer.get("tagline")),
        plot=plot,
        genres=genres,
        tags=without_genres(clean_list(answer.get("tags")), genres),
        best_times=times_of_best_frames(answer.get("best_frames"), frames),
        model=model,
    )


def without_genres(tags: list[str], genres: list[str]) -> list[str]:
    """Models like to repeat the genres as tags. Jellyfin shows both, so once is enough."""
    genre_words = {genre.casefold() for genre in genres}
    return [tag for tag in tags if tag.casefold() not in genre_words]


def notes_from_scenes(scenes, frames: list[Frame]) -> list[Note]:
    """One pass: "0-2: two people meet" belongs to frame 0."""
    notes = []
    for scene in clean_list(scenes):
        match = SCENE_NOTE.match(scene)
        if match and int(match["first"]) < len(frames):
            notes.append(Note(frames[int(match["first"])].time, match["text"]))
    return notes


def notes_from_frames(items, frames: list[Frame]) -> list[Note]:
    """Two passes: the model has written a note for every frame."""
    notes = []
    for item in items if isinstance(items, list) else []:
        number = item.get("number") if isinstance(item, dict) else None
        text = clean_text(item.get("action")) if isinstance(item, dict) else ""
        if isinstance(number, int) and 0 <= number < len(frames) and text:
            notes.append(Note(frames[number].time, text))
    return notes


def people_from_notes(notes: dict, frames: list[Frame]) -> list[Person]:
    first_time = {}
    for item in notes.get("frames") or []:
        number = item.get("number")
        for label in item.get("who") or []:
            if label not in first_time and isinstance(number, int) and 0 <= number < len(frames):
                first_time[label] = frames[number].time

    people = []
    for person in notes.get("people") or []:
        text = clean_text(person.get("description"))
        if text:
            people.append(Person(text, first_time.get(person.get("label"))))
    return people


def times_of_best_frames(numbers, frames: list[Frame]) -> list[float]:
    times = []
    for number in numbers if isinstance(numbers, list) else []:
        if isinstance(number, int) and 0 <= number < len(frames) and frames[number].time not in times:
            times.append(frames[number].time)
    return prefer_sharp(frames, times)


def clean_text(value) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def clean_list(values) -> list[str]:
    cleaned = []
    seen = set()
    for value in values if isinstance(values, list) else []:
        text = clean_text(value)
        if text and text.lower() not in seen:
            seen.add(text.lower())
            cleaned.append(text)
    return cleaned


def without_repeats(text: str) -> str:
    """Drops sentences that say again what was already said."""
    kept = []
    for sentence in split_sentences(text):
        is_new = True
        for earlier in kept:
            if difflib.SequenceMatcher(None, sentence.lower(), earlier.lower()).ratio() > SAME_SENTENCE:
                is_new = False
                break
        if is_new:
            kept.append(sentence)
    return " ".join(kept)


def split_sentences(text: str) -> list[str]:
    return re.split(r"(?<=[.!?])\s+", text)


def every_second(frames: list[Frame]) -> list[Frame]:
    return frames[::2]


def clock(seconds: float) -> str:
    minutes, rest = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{rest:02d}"
    return f"{minutes}:{rest:02d}"
