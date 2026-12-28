# Contributing

Thank you for your interest. Small fixes are welcome as a pull request at once. For something bigger open an issue first.

```bash
git clone https://github.com/hortitron/jellyfin-vision-tagger.git && cd jellyfin-vision-tagger
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest
.venv/bin/ruff check . && .venv/bin/ruff format .
```

The tests need ffmpeg, but no Ollama and no Jellyfin: small fake servers in `tests/conftest.py` stand in for them.

- The command line and the admin page use the same core. Put logic there, not into `web/`.
- The main function of a file is at the top and reads like a table of contents. One function does one step.
- A file without our mark is never overwritten or deleted. A change there needs a test.
- Prompts live in `src/jellyfin_vision_tagger/prompts`. When you change one, write in the pull request which model and which freely licensed video you tried it on, with the result before and after.
- Texts of the page live in `src/jellyfin_vision_tagger/web/locales`, one file for a language, the English text is the key. They were translated without native speakers: corrections are very welcome, also without any code.
- Never commit private videos, their metadata, or keys. For examples use open films, such as those of the Blender Foundation.
