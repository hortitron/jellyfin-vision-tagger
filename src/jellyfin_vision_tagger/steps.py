"""What is being done with a video right now: the steps, what came out of them, and the words of the model."""

import json
import re
import time
from dataclasses import dataclass, field

from . import stopping

# A string in JSON that may not be finished yet, and the colon after it when it is a name of a field
JSON_TEXT = re.compile(r'"((?:[^"\\]|\\.)*)("?)(\s*:)?')


@dataclass
class Step:
    name: str
    # Which model works, in the steps where one does
    model: str = ""
    started_at: float = field(default_factory=time.monotonic)
    # 0 while the step goes on
    seconds: float = 0
    # A short result, like the number of frames
    note: str = ""
    # A long result: the speech, or the answer of the model while it is being written
    text: str = ""

    @property
    def is_finished(self) -> bool:
        return self.seconds > 0

    def seconds_so_far(self) -> float:
        return self.seconds or time.monotonic() - self.started_at


class Steps:
    """Written by the thread that works, read by the pages."""

    def __init__(self):
        self.all: list[Step] = []
        # Names of all the steps, in order, so that the page can show what is still ahead
        self.planned: list[str] = []

    @property
    def current(self) -> Step | None:
        return self.all[-1] if self.all and not self.all[-1].is_finished else None

    @property
    def ahead(self) -> list[str]:
        if not self.current or self.current.name not in self.planned:
            return []
        return self.planned[self.planned.index(self.current.name) + 1 :]

    def begin(self, name: str, model: str = "") -> None:
        stopping.check()
        self.finish()
        self.all.append(Step(name, model))

    def finish(self) -> None:
        if self.current:
            self.current.seconds = self.current.seconds_so_far() or 0.001

    def note(self, note: str) -> None:
        if self.current:
            self.current.note = note

    def write(self, text: str) -> None:
        if self.current:
            self.current.text = text


def readable(answer: str) -> str:
    """The JSON of a model as plain lines, also when it is only half written."""
    if not answer.lstrip().startswith("{"):
        return answer
    lines = []
    name = ""
    for text, _, colon in JSON_TEXT.findall(answer):
        if colon:
            name = text
            continue
        words = unescape(text).strip()
        if words:
            lines.append(f"{name}: {words}" if name else words)
        # The other texts of a list go without the name.
        name = ""
    return "\n".join(lines)


def unescape(text: str) -> str:
    try:
        return json.loads(f'"{text}"')
    except ValueError:
        return text.rstrip("\\")
