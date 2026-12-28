import socket
import urllib.request

import pytest

from jellyfin_vision_tagger import cli, lookup
from jellyfin_vision_tagger.config import LookupSettings, load_config, save_config
from jellyfin_vision_tagger.jellyfin import Jellyfin, JellyfinError
from jellyfin_vision_tagger.network import Isolated, check_own_network, open_url
from jellyfin_vision_tagger.ollama import Ollama, OllamaError


@pytest.fixture
def isolated(config):
    config.network.isolated = True
    save_config(config)


@pytest.fixture
def addresses(monkeypatch):
    """Names and their addresses, instead of the real DNS."""
    known = {}
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port: [(0, 0, 0, "", (known.get(host, host), 0))])
    return known


@pytest.mark.parametrize("address", ["127.0.0.1", "192.168.1.5", "10.0.0.2", "172.17.0.1", "100.101.1.1", "fd00::5"])
def test_own_network_is_open(addresses, address):
    addresses["server"] = address
    check_own_network("http://server:8096")


@pytest.mark.parametrize("address", ["8.8.8.8", "2606:4700::1111"])
def test_internet_is_closed(addresses, isolated, address):
    addresses["server.example"] = address
    with pytest.raises(Isolated):
        open_url(urllib.request.Request("http://server.example/"), 1)
    with pytest.raises(JellyfinError, match="server.example is outside"):
        Jellyfin("http://server.example", "key").check()
    with pytest.raises(OllamaError, match="isolated from the internet"):
        Ollama("http://server.example").models()


def test_ollama_at_home_still_works(isolated, ollama):
    assert Ollama(ollama.url).models()


def test_server_at_home_cannot_redirect_outside(isolated, ollama, addresses, monkeypatch):
    addresses["server.example"] = "8.8.8.8"
    from jellyfin_vision_tagger.network import CheckedRedirects

    request = urllib.request.Request(ollama.url)
    with pytest.raises(Isolated):
        CheckedRedirects().redirect_request(request, None, 302, "", {}, "http://server.example/")


def test_nothing_is_searched_or_downloaded(isolated, addresses, tmp_path, monkeypatch, ollama):
    monkeypatch.setattr(cli, "download", None)
    config = load_config()
    config.download.folder = str(tmp_path)
    save_config(config)

    addresses["en.wikipedia.org"] = "8.8.8.8"
    assert lookup.look_up("Colour bars", None, LookupSettings(enabled=True)) is None
    monkeypatch.setattr("sys.argv", ["jvt", "https://video.example/1"])
    assert cli.main() != 0
    with pytest.raises(OllamaError):
        list(Ollama(ollama.url).pull("see:new"))


def test_model_in_the_cloud_does_not_get_frames(isolated, ollama):
    with pytest.raises(OllamaError, match="runs in the cloud"):
        Ollama(ollama.url).ask("qwen3-vl:235b-cloud", "Look", [], {}, 2048, 100)
    assert not ollama.questions()


def test_environment_switch(monkeypatch):
    monkeypatch.setenv("JVT_ISOLATED", "1")
    assert load_config().network.isolated
