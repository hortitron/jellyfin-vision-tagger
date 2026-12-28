"""Every language must have every text of the admin page, with the same {values}."""

import json
import re
from pathlib import Path

import pytest

import jellyfin_vision_tagger
from jellyfin_vision_tagger.library import KINDS
from jellyfin_vision_tagger.prompts_store import TEMPLATES
from jellyfin_vision_tagger.runner import STAGES
from jellyfin_vision_tagger.web.i18n import ENGLISH, FOLDER, LANGUAGES, translate

PACKAGE = Path(jellyfin_vision_tagger.__file__).parent
IN_TEMPLATE = re.compile(r"""\bt\(\s*(?:"([^"]+)"|'([^']+)')""")
IN_CODE = re.compile(r'\bText\(\s*"([^"]+)"')
VALUE = re.compile(r"{(\w+)}")


def texts_of_the_program() -> set[str]:
    texts = set(KINDS.values()) | set(TEMPLATES.values()) | set(STAGES)
    for template in (PACKAGE / "web" / "templates").glob("*.html"):
        for match in IN_TEMPLATE.finditer(template.read_text(encoding="utf-8")):
            texts.add(match[1] or match[2])
    for module in PACKAGE.rglob("*.py"):
        texts |= set(IN_CODE.findall(module.read_text(encoding="utf-8")))
    return texts


def test_twenty_languages_with_ukrainian_and_without_russian():
    assert len(LANGUAGES) == 20
    assert "uk" in LANGUAGES
    assert "ru" not in LANGUAGES


@pytest.mark.parametrize("language", [code for code in LANGUAGES if code != ENGLISH])
def test_language_is_complete(language):
    catalog = json.loads((FOLDER / f"{language}.json").read_text(encoding="utf-8"))
    texts = texts_of_the_program()

    assert sorted(texts - set(catalog)) == []
    assert sorted(set(catalog) - texts) == []
    for text, translation in catalog.items():
        assert translation.strip(), text
        assert sorted(VALUE.findall(text)) == sorted(VALUE.findall(translation)), text
        assert "\u2014" not in translation, text


def test_unknown_text_stays_english():
    assert translate(ENGLISH, "Saved") == "Saved"
    assert translate(ENGLISH, "{number} min", number=3) == "3 min"
