"""Prompt templates: standard ones from the package and the user's own sets.

A set is a folder in <home>/prompts/<name>/. It holds only the changed templates,
the rest come from the standard set. Placeholders look like {{file_name}}.
"""

import re
import shutil
from pathlib import Path

from .config import home_folder
from .text import Text

STANDARD_FOLDER = Path(__file__).parent / "prompts"
STANDARD_SET = "default"
SET_NAME = re.compile(r"^[\w][\w -]{0,40}$")
PLACEHOLDER = re.compile(r"\{\{(\w+)\}\}")

TEMPLATES = {
    "one_pass": "One pass: frames to description",
    "observe": "Two passes, step 1: notes about the frames",
    "write": "Two passes, step 2: description from the notes",
    "series": "Description of a whole series or season",
    "kinds/general": "Kind: general",
    "kinds/series": "Kind: series",
    "kinds/movie": "Kind: movie",
    "kinds/talk": "Kind: talk",
    "kinds/event": "Kind: event",
    "kinds/travel": "Kind: travel",
    "kinds/screen": "Kind: screen recording",
}


class PromptError(Exception):
    """A wrong name of a set or template."""


def list_sets() -> list[str]:
    folder = home_folder() / "prompts"
    own_sets = []
    if folder.is_dir():
        own_sets = sorted(item.name for item in folder.iterdir() if item.is_dir())
    return [STANDARD_SET, *own_sets]


def read_template(set_name: str, template: str) -> str:
    check_template(template)
    if set_name != STANDARD_SET:
        own_file = set_folder(set_name) / f"{template}.txt"
        if own_file.exists():
            return own_file.read_text(encoding="utf-8")
    return (STANDARD_FOLDER / f"{template}.txt").read_text(encoding="utf-8")


def save_template(set_name: str, template: str, text: str) -> None:
    check_template(template)
    if set_name == STANDARD_SET:
        raise PromptError(Text("The standard set cannot be changed. Save the text under another name."))
    target = set_folder(set_name) / f"{template}.txt"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text.replace("\r\n", "\n"), encoding="utf-8")


def reset_template(set_name: str, template: str) -> None:
    check_template(template)
    if set_name != STANDARD_SET:
        (set_folder(set_name) / f"{template}.txt").unlink(missing_ok=True)


def delete_set(set_name: str) -> None:
    if set_name == STANDARD_SET:
        raise PromptError(Text("The standard set cannot be deleted"))
    shutil.rmtree(set_folder(set_name), ignore_errors=True)


def set_folder(set_name: str) -> Path:
    # The name becomes a folder name, so dots and slashes are not allowed.
    if not SET_NAME.match(set_name):
        raise PromptError(Text("Use letters, digits, spaces, - and _ in the name of a set"))
    return home_folder() / "prompts" / set_name


def check_template(template: str) -> None:
    if template not in TEMPLATES:
        raise PromptError(f"Unknown template: {template}")


def fill(template_text: str, values: dict[str, str]) -> str:
    """Puts values into {{placeholders}}. An unknown placeholder stays visible, so a typo is easy to notice."""

    def value_of(match: re.Match) -> str:
        return values.get(match[1], match[0])

    filled = PLACEHOLDER.sub(value_of, template_text)
    # Facts that are not known leave empty lines behind.
    return re.sub(r"\n{3,}", "\n\n", filled).strip()


def placeholders_of(template: str) -> list[str]:
    standard_text = read_template(STANDARD_SET, template)
    return sorted(set(PLACEHOLDER.findall(standard_text)))
