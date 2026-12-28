import os
import stat
import sys
from pathlib import Path

import pytest

from jellyfin_vision_tagger import cli
from jellyfin_vision_tagger.config import (
    Config,
    JellyfinServer,
    config_path,
    load_config,
    load_saved_config,
    matching_preset,
    password_matches,
    save_config,
)
from jellyfin_vision_tagger.nfo import nfo_path


@pytest.fixture
def jvt(config, monkeypatch):
    save_config(config)

    def start(*arguments) -> int:
        monkeypatch.setattr(sys, "argv", ["jvt", *map(str, arguments)])
        return cli.main()

    return start


def test_tag_check_and_clean(jvt, add_video, library, monkeypatch, capsys):
    video = add_video("Trips/Sea.mp4")

    assert jvt(library) == 0
    assert nfo_path(video).exists()

    assert jvt(library) == 0
    assert "Nothing to do" in capsys.readouterr().out

    assert jvt(library, "--check") == 0
    assert "done 1, new 0, NFO made by others 0" in capsys.readouterr().out

    monkeypatch.setattr("builtins.input", lambda question: "n")
    jvt(library, "--clean")
    assert nfo_path(video).exists()

    jvt(library, "--clean", "--yes")
    assert [path.name for path in library.rglob("*") if path.is_file()] == ["Sea.mp4"]


def test_dry_run_writes_nothing(jvt, add_video, library, capsys):
    video = add_video("Sea.mp4")

    assert jvt(library, "--dry-run") == 0

    assert "<title>Colour bars</title>" in capsys.readouterr().out
    assert not nfo_path(video).exists()


def test_refusal_changes_exit_code(jvt, add_video, library, ollama):
    add_video("Sea.mp4")
    ollama.next_answers = ["I cannot describe this."]

    assert jvt(library) == 1


def test_missing_model_is_downloaded(jvt, add_video, library, ollama):
    add_video("Sea.mp4")

    assert jvt(library, "--vision-model", "see:new") == 0

    assert "see:new" in ollama.models


def test_model_without_vision_is_an_error(jvt, add_video, library, capsys):
    add_video("Sea.mp4")

    assert jvt(library, "--vision-model", "write:8b") == 1
    assert "cannot look at pictures" in capsys.readouterr().out


def test_option_is_stronger_than_preset():
    config = Config()
    config.ollama.big_model = "big"

    cli.apply_options(config, cli.read_options(["x", "--preset", "max", "--frames", "9", "--one-pass"]))

    assert (config.frames.count, config.frames.two_pass) == (9, False)
    assert (config.ollama.vision_model, config.ollama.context) == ("big", 32768)


def test_link_is_downloaded_first(jvt, add_video, library, config, monkeypatch):
    config.download.folder = str(library)
    save_config(config)
    video = add_video("Clip.mp4")
    monkeypatch.setattr(cli, "download", lambda link, folder: [video])

    assert jvt("https://example.org/clip") == 0
    assert nfo_path(video).exists()


def test_push_without_model(jvt, add_video, library, config, jellyfin, ollama):
    config.jellyfin = [JellyfinServer("home", "Home", jellyfin.url, jellyfin.KEY)]
    save_config(config)
    add_video("Sea.mp4")

    assert jvt(library, "--push") == 0

    assert jellyfin.scans == 1
    assert ollama.questions() == []


def test_config_survives_saving_and_is_private():
    config = Config()
    config.jellyfin = [JellyfinServer("home", "Home", "http://127.0.0.1:8096", "secret")]
    config.output.language = "Українська"

    save_config(config)

    assert load_config() == config
    # Windows has no such rights, there the folder of the user is private.
    if os.name != "nt":
        assert stat.S_IMODE(config_path().stat().st_mode) == 0o600


def test_saving_waits_for_a_reader(monkeypatch):
    """Windows refuses to replace a file that is being read."""
    replace = Path.replace
    refusals = [PermissionError(), PermissionError()]

    def refuse_twice(draft, target):
        if refusals:
            raise refusals.pop()
        return replace(draft, target)

    monkeypatch.setattr(Path, "replace", refuse_twice)

    save_config(Config())

    assert config_path().exists()


def test_unknown_keys_are_ignored():
    config_path().parent.mkdir(parents=True)
    config_path().write_text("old = 1\n[frames]\ncount = 7\nremoved = true\n")

    assert load_config().frames.count == 7


def test_environment_is_not_saved(monkeypatch):
    monkeypatch.setenv("JELLYFIN_API_KEY", "from-environment")
    monkeypatch.setenv("JVT_PASSWORD", "open sesame")

    assert [server.api_key for server in load_config().jellyfin] == ["from-environment"]
    assert password_matches("open sesame", load_config().web.password_hash)
    assert not password_matches("wrong", load_config().web.password_hash)
    assert load_saved_config().jellyfin == []


def test_normal_preset_is_the_default():
    assert matching_preset(Config()) == "normal"


def test_one_server_written_by_hand():
    config_path().parent.mkdir(parents=True)
    config_path().write_text('[jellyfin]\nurl = "http://nas:8096"\napi_key = "secret"\n')

    first = load_config().jellyfin
    second = load_config().jellyfin

    assert [(server.title, server.api_key) for server in first] == [("nas:8096", "secret")]
    assert first[0].id
    assert first == second


def test_section_without_key_is_not_a_server():
    config_path().parent.mkdir(parents=True)
    config_path().write_text('[jellyfin]\nurl = "http://127.0.0.1:8096"\napi_key = ""\n')

    assert load_config().jellyfin == []
