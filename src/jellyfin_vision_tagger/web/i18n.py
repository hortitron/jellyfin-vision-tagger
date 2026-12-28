"""Languages of the admin page. English texts are the keys, locales/<code>.json holds the translations."""

import functools
import json
from pathlib import Path

from fastapi import Request

from ..text import Text

FOLDER = Path(__file__).parent / "locales"
COOKIE = "jvt_language"
ENGLISH = "en"
LANGUAGES = {
    "en": "English",
    "uk": "Українська",
    "cs": "Čeština",
    "da": "Dansk",
    "de": "Deutsch",
    "es": "Español",
    "fi": "Suomi",
    "fr": "Français",
    "hu": "Magyar",
    "it": "Italiano",
    "ja": "日本語",
    "ko": "한국어",
    "nl": "Nederlands",
    "pl": "Polski",
    "pt": "Português",
    "ro": "Română",
    "sk": "Slovenčina",
    "sv": "Svenska",
    "tr": "Türkçe",
    "zh": "简体中文",
}


def choose_language(request: Request) -> str:
    """The choice of the user, then the first language of the browser that we have, then English."""
    chosen = request.cookies.get(COOKIE)
    if chosen in LANGUAGES:
        return chosen
    # "de-AT,de;q=0.9,en;q=0.8": browsers send the languages in the order of preference.
    for item in request.headers.get("Accept-Language", "").split(","):
        code = item.split(";")[0].strip().lower().split("-")[0]
        if code in LANGUAGES:
            return code
    return ENGLISH


def translate(language: str, text: str, **values) -> str:
    """A text without a translation stays English."""
    template = text
    if isinstance(text, Text):
        template = text.template
        values = {**text.values, **values}
    translated = catalog(language).get(template, template)
    if not values:
        return str(translated)
    return translated.format(**{name: translated_value(language, value) for name, value in values.items()})


def translated_value(language: str, value):
    return translate(language, value) if isinstance(value, Text) else value


@functools.cache
def catalog(language: str) -> dict[str, str]:
    if language == ENGLISH:
        return {}
    return json.loads((FOLDER / f"{language}.json").read_text(encoding="utf-8"))
