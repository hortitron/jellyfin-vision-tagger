import re
import time
from html import unescape
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from jellyfin_vision_tagger.config import JellyfinServer, Library, config_path, load_config, save_config
from jellyfin_vision_tagger.nfo import nfo_path, read_description
from jellyfin_vision_tagger.runner import Runner
from jellyfin_vision_tagger.web.app import PasswordNeeded, create_app, run_server
from jellyfin_vision_tagger.web.jellyfin_pages import local_folder

LOCAL = "http://127.0.0.1:8099"
TABS = ("/libraries", "/jellyfin", "/models", "/frames", "/prompts")


@pytest.fixture
def client(config, library) -> TestClient:
    config.libraries = [Library(path=str(library.resolve()), name="Home")]
    save_config(config)
    return TestClient(create_app(), base_url=LOCAL)


def wait_for(condition, seconds: float = 20) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "It took too long"
        time.sleep(0.02)


@pytest.mark.parametrize("tab", TABS)
def test_every_tab_opens(client, tab):
    answer = client.get(tab)

    assert answer.status_code == 200
    assert 'aria-current="page"' in answer.text


@pytest.mark.parametrize("tab", TABS)
def test_tabs_open_when_nothing_answers(client, config, tab):
    config.ollama.url = "http://127.0.0.1:9"
    config.jellyfin = [JellyfinServer("off", "Off", "http://127.0.0.1:9", "key")]
    save_config(config)

    assert client.get(tab).status_code == 200


def test_describe_folder(client, add_video, library):
    video = add_video("Trips/Sea.mp4").resolve()

    answer = client.post("/folder/describe", data={"path": str(library)})

    assert "Added to the queue: 1" in answer.text
    wait_for(nfo_path(video).exists)
    wait_for(lambda: "Described: 1, refused: 0, failed: 0" in client.get("/status").text)
    page = client.get("/folder", params={"path": str(library)}).text
    assert "<b>1</b>with metadata" in page
    assert "/video/frame?path=" in page
    assert "nothing to describe" in client.post("/folder/describe", data={"path": str(library)}).text


def test_video_page_shows_frames_notes_and_text(client, add_video):
    video = add_video("Sea.mp4").resolve()
    page = client.get("/video", params={"path": str(video)}).text
    assert "There is no description yet" in page
    assert client.get("/video/frames", params={"path": str(video)}).text.count("<figure>") == 4
    assert client.get("/video/frame", params={"path": str(video), "index": 0}).headers["Content-Type"] == "image/jpeg"
    assert client.get("/video/frame", params={"path": str(video), "index": 99}).status_code == 404

    client.post("/video/describe", data={"path": str(video)})

    wait_for(nfo_path(video).exists)
    wait_for(lambda: "Edit the text" in client.get("/video", params={"path": str(video)}).text)
    page = client.get("/video", params={"path": str(video)}).text
    assert "Colour bars appear" in page
    assert "A person behind the camera" in page
    wait_for(lambda: client.get("/").url.path in ("/video", "/libraries"))


def test_text_is_edited_on_the_page(client, add_video, library):
    video = add_video("Sea.mp4").resolve()
    client.post("/video/describe", data={"path": str(video)})
    wait_for(nfo_path(video).exists)
    wait_for(lambda: "Edit the text" in client.get("/video", params={"path": str(video)}).text)

    fields = {"path": str(video), "title": "Our <sea>", "plot": "We swam.", "tags": "sea, summer, sea"}
    page = client.post("/video/text", data=fields).text

    assert "Our &lt;sea&gt;" in page
    assert "Our <sea>" not in page
    assert read_description(nfo_path(video)).tags == ["sea", "summer"]
    # The whole folder again: the edited text stays. This very video again: the user has asked for it.
    client.post("/folder/describe", data={"path": str(library), "redo": "true"})
    assert read_description(nfo_path(video)).title == "Our <sea>"
    client.post("/video/describe", data={"path": str(video)})
    wait_for(lambda: read_description(nfo_path(video)).title != "Our <sea>")


def test_foreign_nfo_is_read_only(client, add_video):
    video = add_video("Sea.mp4").resolve()
    nfo_path(video).write_text("<movie><title>By hand</title><plot>Old.</plot></movie>")

    page = client.get("/video", params={"path": str(video)}).text
    assert "made by another program" in page
    assert "Edit the text" not in page

    client.post("/video/text", data={"path": str(video), "title": "Other"})
    client.post("/video/describe", data={"path": str(video)})
    assert client.get("/status").status_code == 200
    assert nfo_path(video).read_text() == "<movie><title>By hand</title><plot>Old.</plot></movie>"


def test_refused_video_is_repeated_with_another_model(client, add_video, ollama):
    video = add_video("Sea.mp4").resolve()
    ollama.next_answers = ["I cannot describe this video."]
    client.post("/video/describe", data={"path": str(video)})
    wait_for(lambda: "The model refused" in client.get("/libraries").text)
    assert not nfo_path(video).exists()
    assert "Another model may help" in client.get("/video", params={"path": str(video)}).text

    client.post("/video/describe", data={"path": str(video), "model": "see:other"})

    wait_for(nfo_path(video).exists)
    assert "see:other" in nfo_path(video).read_text()


def test_jobs_show_what_runs_waits_and_is_ready(client, add_video, library, ollama):
    assert "Nothing is running" in client.get("/status").text
    for number in range(1, 8):
        add_video(f"Bees/Season 1/Bees S01E0{number}.mp4")

    client.post("/queue/pause")
    client.post("/folder/describe", data={"path": str(library)})
    wait_for(lambda: "Paused" in client.get("/status").text)
    paused = client.get("/status").text
    assert "Bees S01E01" in paused
    assert "and 3 more" in paused

    client.post("/queue/resume")
    wait_for(lambda: "Described: 7, refused: 0, failed: 0" in client.get("/status").text)
    ready = client.get("/status").text
    assert ready.count('class="done"') == 4
    assert "Bees S01E07" in ready

    # Results of a removed library would only lead to closed pages
    client.post("/libraries/remove", data={"path": str(library)})
    assert "Bees S01E07" not in client.get("/status").text


def test_new_job_takes_only_the_chosen_folders(client, add_video, library, ollama):
    sea = add_video("Trips/Sea.mp4").resolve()
    party = add_video("Parties/Cake.mp4").resolve()
    wait_for(lambda: "Trips" in client.get("/jobs/new").text)
    assert "Parties" in client.get("/jobs/folders", params={"library": str(library)}).text
    before = load_config()

    choice = {
        "library": str(library),
        "scope": "folders",
        "folders": [str(sea.parent)],
        "language": "Czech",
        "preset": "max",
    }
    answer = client.post("/jobs/add", data=choice)

    assert "Added to the queue: 1" in answer.text
    wait_for(lambda: "Described: 1, refused: 0, failed: 0" in client.get("/status").text)
    assert nfo_path(sea).exists()
    assert not nfo_path(party).exists()
    assert "Czech" in ollama.questions()[-1]["prompt"]
    assert ollama.questions()[-1]["options"]["num_ctx"] == 32768
    # The choices belong to the job, the settings of the program stay
    assert load_config() == before


def test_new_job_without_folders_takes_the_whole_library(client, add_video, library):
    add_video("Trips/Sea.mp4")
    add_video("Parties/Cake.mp4")

    assert "Added to the queue: 2" in client.post("/jobs/add", data={"library": str(library)}).text


def test_new_job_needs_a_connected_library(client, tmp_path):
    assert client.post("/jobs/add", data={"library": str(tmp_path)}).status_code == 404

    client.post("/libraries/remove", data={"path": load_config().libraries[0].path})
    assert "Connect a library" in client.get("/jobs/new").text


def test_status_tells_the_page_when_something_changed(client):
    token = re.search(r'name="seen" value="([^"]+)"', client.get("/status").text)[1]
    same = client.get("/status", params={"seen": token})
    other = client.get("/status", params={"seen": "0.old"})

    assert other.headers["HX-Trigger"] == "work-changed"
    if token in same.text:
        assert "HX-Trigger" not in same.headers


def test_status_is_not_drawn_again_without_news(client):
    def nothing_new() -> bool:
        drawn = re.search(r'name="drawn" value="([^"]+)"', client.get("/status").text)[1]
        return client.get("/status", params={"drawn": drawn}).status_code == 204

    # The first answers may differ: the check of Ollama and Jellyfin has just begun
    wait_for(nothing_new)


def test_add_and_remove_library(client, tmp_path):
    folder = tmp_path / "More"
    folder.mkdir()

    assert "is connected" in client.post("/libraries/add", data={"path": str(folder), "kind": "talk"}).text
    assert load_config().libraries[-1].kind == "talk"
    client.post("/libraries/kind", data={"path": str(folder.resolve()), "kind": "movie"})
    assert load_config().libraries[-1].kind == "movie"
    assert "already" in client.post("/libraries/add", data={"path": str(folder)}).text
    assert "There is no folder" in client.post("/libraries/add", data={"path": "/no/such"}).text

    client.post("/libraries/remove", data={"path": str(folder.resolve())})
    assert len(load_config().libraries) == 1
    assert folder.exists()


@pytest.mark.parametrize("path", ["/etc", "../..", "/"])
def test_paths_outside_libraries_are_closed(client, path):
    for page in ("/video", "/folder", "/video/frames"):
        assert client.get(page, params={"path": path}).status_code == 404
    assert client.get("/video/frame", params={"path": path, "index": 0}).status_code == 404
    for action in ("/folder/describe", "/video/describe", "/video/text"):
        assert client.post(action, data={"path": path}).status_code == 404


def test_language_of_the_page(client):
    assert 'lang="uk"' in client.get("/frames", headers={"Accept-Language": "ru,uk;q=0.8,en;q=0.5"}).text
    assert 'lang="en"' in client.get("/frames", headers={"Accept-Language": "ru"}).text

    answer = client.post("/language", data={"language": "de"}, headers={"Referer": LOCAL + "/frames"})

    assert answer.url.path == "/frames"
    assert 'lang="de"' in answer.text
    moved = client.post(
        "/language",
        data={"language": "xx"},
        headers={"Referer": "http://evil.example//evil.example/x", "Origin": LOCAL},
        follow_redirects=False,
    )
    assert moved.headers["Location"].startswith("/evil.example/x")


def test_search_outside_is_a_setting(client):
    assert not load_config().lookup.enabled

    page = client.post("/frames/save", data={"search": "on", "wikipedia": "UK", "tmdb_key": "only-for-tests"}).text

    lookup = load_config().lookup
    assert (lookup.enabled, lookup.wikipedia, lookup.tmdb_key) == (True, "uk", "only-for-tests")
    assert "only-for-tests" not in page
    client.post("/frames/save", data={"forget_tmdb_key": "on"})
    assert (load_config().lookup.enabled, load_config().lookup.tmdb_key) == (False, "")


def test_jellyfin_key_is_never_shown(client, jellyfin):
    key = "only-for-tests-cdef"
    jellyfin.KEY = key
    client.post("/jellyfin/save", data={"url": jellyfin.url, "api_key": key, "rescan_after": "true"})
    server = load_config().jellyfin[0]
    same = {"server_id": server.id, "url": jellyfin.url}

    page = client.get("/jellyfin").text

    assert key not in page
    assert "cdef" in page
    assert "Trips" in client.get(f"/jellyfin/{server.id}/libraries").text
    assert "Connected: Home" in client.post("/jellyfin/check", data=same).text
    wrong = client.post("/jellyfin/check", data={**same, "api_key": "wrong"}).text
    assert "does not accept this API key" in wrong
    # An empty field keeps the saved key.
    client.post("/jellyfin/save", data={**same, "name": "Living room", "api_key": ""})
    saved = load_config().jellyfin
    assert [(item.id, item.name, item.api_key) for item in saved] == [(server.id, "Living room", key)]


def test_several_jellyfin_servers(client, jellyfin):
    client.post("/jellyfin/save", data={"name": "Home", "url": jellyfin.url, "api_key": jellyfin.KEY})
    client.post("/jellyfin/save", data={"name": "Parents", "url": "http://127.0.0.1:9", "api_key": "other key"})
    home, parents = load_config().jellyfin

    page = client.get("/jellyfin").text
    assert "Home" in page
    assert "Parents" in page
    # A server that is switched off spoils only its own part of the page.
    assert "Nothing answers" in client.get(f"/jellyfin/{parents.id}/libraries").text
    assert "Trips" in client.get(f"/jellyfin/{home.id}/libraries").text
    again = client.post("/jellyfin/save", data={"url": jellyfin.url + "/", "api_key": "any"}).text
    assert "already in the list" in again

    client.post("/jellyfin/remove", data={"server_id": parents.id})
    assert load_config().jellyfin == [home]
    assert client.get(f"/jellyfin/{parents.id}/libraries").status_code == 404


def test_models_are_chosen_and_downloaded(client, ollama):
    answer = client.post("/models/save", data={"vision_model": "write:8b", "writer_model": "see:4b"})
    assert "cannot look at pictures" in answer.text
    assert load_config().ollama.writer_model == "see:4b"

    client.post("/models/download", data={"name": "see:new"})

    wait_for(lambda: "is downloaded" in client.get("/models/download").text)
    assert "see:new" in client.get("/models").text


def test_presets_and_own_frames(client):
    client.post("/frames/preset/max")
    assert load_config().frames.count == 20

    fields = {"count": "500", "method": "scenes", "width": "abc", "skip_start_percent": "10", "speech": "on"}
    forecast = client.post("/frames/forecast", data={**fields, "count": "6"}).text
    assert forecast.count('class="mark"') == 6
    assert load_config().frames.count == 20

    client.post("/frames/save", data=fields)
    config = load_config()
    assert (config.frames.count, config.frames.method, config.frames.width) == (60, "scenes", 1280)
    assert config.speech.enabled
    assert not config.frames.two_pass


def test_prompt_is_tried_before_writing(client, add_video, ollama):
    video = add_video("Sea.mp4").resolve()
    data = {"template": "one_pass", "set_name": "default", "text": "Tell about {{file_name}}", "video": str(video)}

    client.post("/prompts/try", data=data)
    wait_for(lambda: "Write this result" in client.get("/prompts/try").text)

    assert ollama.questions()[-1]["prompt"] == "Tell about Sea"
    assert not nfo_path(video).exists()

    assert "Written" in client.post("/prompts/write").text
    assert nfo_path(video).exists()


def test_prompt_sets(client):
    data = {"template": "write", "set_name": "default", "text": "Mine <b>", "new_set": ""}
    assert "cannot be changed" in client.post("/prompts/save", data=data).text

    page = client.post("/prompts/save", data={**data, "new_set": "Short"}).text
    assert "Mine <b>" in unescape(page)
    assert "Mine <b>" not in page

    client.post("/prompts/settings", data={"active_set": "Short", "language": "Ukrainian"})
    assert (load_config().output.prompt_set, load_config().output.language) == ("Short", "Ukrainian")

    # A set of one's own can be edited and deleted right in the list, the standard one cannot
    page = client.get("/prompts", params={"set_name": "default"}).text
    assert page.count('action="/prompts/delete"') == 1
    assert "/prompts?set_name=Short" in page
    client.post("/prompts/save", data={**data, "set_name": "Short", "text": "Changed"})
    assert "Changed" in client.get("/prompts", params={"set_name": "Short", "template": "write"}).text
    # Another set in use leaves the language alone
    client.post("/prompts/settings", data={"active_set": "Short"})
    assert load_config().output.language == "Ukrainian"

    client.post("/prompts/delete", data={"set_name": "Short"})
    assert load_config().output.prompt_set == "default"


def test_network_address_needs_password():
    with pytest.raises(PasswordNeeded):
        run_server("0.0.0.0", 8099)


def test_password(client, monkeypatch):
    monkeypatch.setattr("jellyfin_vision_tagger.web.app.WRONG_PASSWORD_DELAY", 0)
    monkeypatch.setenv("JVT_PASSWORD", "open sesame")

    assert client.get("/frames").url.path == "/login"
    assert client.get("/status", headers={"HX-Request": "true"}).headers["HX-Redirect"] == "/login"
    assert "Wrong password" in client.post("/login", data={"password": "no"}).text

    assert client.post("/login", data={"password": "open sesame"}).url.path == "/libraries"
    assert client.get("/status").status_code == 200
    assert "open sesame" not in config_path().read_text()


def test_other_sites_cannot_send_commands(client):
    assert client.post("/queue/stop", headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.post("/queue/stop", headers={"Origin": LOCAL}).status_code == 200
    assert client.get("/frames", headers={"Host": "evil.example"}).status_code == 403


def keys_sent_to(server) -> list[str]:
    """Requests of the Jellyfin client. The status page asks Ollama for /api/ps in the background all the time."""
    return [path for _, path, _ in server.requests if path != "/api/ps"]


def test_saved_key_does_not_go_to_another_server(client, config, jellyfin, ollama):
    config.jellyfin = [JellyfinServer("home", "Home", jellyfin.url, jellyfin.KEY)]
    save_config(config)
    moved = {"server_id": "home", "url": ollama.url}

    assert "enter its API key" in client.post("/jellyfin/check", data=moved).text
    assert "enter its API key" in client.post("/jellyfin/save", data=moved).text
    assert keys_sent_to(ollama) == []
    assert load_config().jellyfin[0].url == jellyfin.url

    client.post("/jellyfin/save", data={**moved, "api_key": "its own key"})
    server = load_config().jellyfin[0]
    assert (server.url, server.api_key) == (ollama.url, "its own key")


def test_server_from_environment_is_not_changed_here(client, monkeypatch, jellyfin, ollama):
    monkeypatch.setenv("JELLYFIN_API_KEY", jellyfin.KEY)
    monkeypatch.setenv("JELLYFIN_URL", jellyfin.url)

    answer = client.post("/jellyfin/save", data={"server_id": "environment", "url": ollama.url, "api_key": "any"})

    assert "JELLYFIN_API_KEY" in answer.text
    assert "Trips" in client.get("/jellyfin/environment/libraries").text
    assert load_config().jellyfin[0].url == jellyfin.url
    assert keys_sent_to(ollama) == []


@pytest.mark.parametrize("host", ["127.0.0.1/login?", "x/static/", "localhost/login#", "evil.example"])
def test_forged_host_does_not_open_the_page(client, monkeypatch, host):
    assert client.get("/frames", headers={"Host": host}).status_code == 403

    monkeypatch.setenv("JVT_PASSWORD", "open sesame")
    answer = client.get("/frames", headers={"Host": host}, follow_redirects=False)
    assert (answer.status_code, answer.headers["Location"]) == (303, "/login")


def test_environment_password_is_hashed_once(monkeypatch):
    monkeypatch.setenv("JVT_PASSWORD", "another one")

    assert load_config().web.password_hash == load_config().web.password_hash


def test_isolation_is_switched_on_the_page(client, ollama):
    assert client.post("/isolation", data={"isolated": "true"}).status_code == 204
    assert load_config().network.isolated

    client.post("/models/download", data={"name": "see:new"})
    wait_for(lambda: "isolated from the internet" in client.get("/models/download").text)
    assert not [path for _, path, _ in ollama.requests if path == "/api/pull"]

    client.post("/isolation")
    assert not load_config().network.isolated


def test_page_loads_nothing_from_other_sites(client):
    assert client.get("/frames").headers["Content-Security-Policy"].startswith("default-src 'self'")


@pytest.mark.parametrize("page", ["", "/", "/web", "/web/#/home", "/web/index.html#/details?id=1"])
def test_address_copied_from_the_browser(client, jellyfin, page):
    client.post("/jellyfin/save", data={"url": jellyfin.url + page, "api_key": jellyfin.KEY})

    assert load_config().jellyfin[0].url == jellyfin.url


def test_folder_of_the_server_is_found_on_a_mounted_disk(tmp_path, monkeypatch, tmp_path_factory):
    monkeypatch.setattr("jellyfin_vision_tagger.web.jellyfin_pages.PLACES_OF_DISKS", (str(tmp_path), "/no/such/place"))
    (tmp_path / "Disk" / "video").mkdir(parents=True)
    (tmp_path / "Disk" / "music").mkdir()
    (tmp_path / "Other" / "music").mkdir(parents=True)

    home = tmp_path_factory.mktemp("me")
    (home / "Movies").mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)

    assert local_folder("/data/disk1/video") == str(tmp_path / "Disk" / "video")
    # Two disks have such a folder: better to ask than to guess.
    assert local_folder("/data/music") == ""
    assert local_folder("/data/photos") == ""
    # Jellyfin in Docker sees the home folder under another name
    assert local_folder("/mac/Movies", server_is_here=True) == str(home / "Movies")
    # The folder of another computer has nothing to do with the home folder here
    assert local_folder("/mac/Movies") == ""


def test_library_page_offers_a_folder_of_this_computer(client, tmp_path, monkeypatch):
    movies = tmp_path / "me" / "Movies"
    movies.mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "me")
    offer = f'data-offer placeholder="{movies}"'
    assert offer in client.get("/libraries").text

    client.post("/libraries/add", data={"path": str(movies)})
    assert offer not in client.get("/libraries").text


def test_downloaded_model_can_be_deleted(client, ollama):
    assert "Also downloaded" in client.get("/models").text

    answer = client.post("/models/delete", data={"name": "write:8b"})
    assert "write:8b is deleted" in answer.text
    assert ollama.models == ["see:4b"]

    answer = client.post("/models/delete", data={"name": "write:8b"})
    assert "model not found" in answer.text


def test_model_stays_while_jobs_wait(client, add_video, library, ollama, monkeypatch):
    # The queue holds its jobs but does not begin them
    monkeypatch.setattr(Runner, "run", lambda self: None)
    add_video("Trips/Sea.mp4")
    client.post("/jobs/add", data={"library": str(library)})

    answer = client.post("/models/delete", data={"name": "see:4b"})
    assert "There are jobs in the queue" in answer.text
    assert "see:4b" in ollama.models


def test_language_of_descriptions_is_chosen_or_typed(client):
    def save(**languages) -> str:
        client.post("/prompts/settings", data={"active_set": "default", **languages})
        return load_config().output.language

    assert save(language="Czech") == "Czech"
    assert save(language="", own_language="Latin") == "Latin"
    # A language outside the list stays chosen, and an empty form changes nothing
    assert "<option selected>Latin</option>" in client.get("/jobs/new").text
    assert save(language="", own_language="") == "Latin"


def test_job_in_work_shows_its_steps_and_can_be_removed(client, add_video, library, ollama):
    ollama.may_answer.clear()
    sea = add_video("Sea.mp4").resolve()
    client.post("/jobs/add", data={"library": str(library)})
    wait_for(lambda: "The model is looking" in client.get("/status").text)

    page = client.get("/video", params={"path": str(sea)}).text
    assert "Taking frames" in page
    assert "not written anything yet" in client.get("/video/answer", params={"path": str(sea)}).text

    client.post("/jobs/remove", data={"path": str(sea), "state": "now"})
    wait_for(lambda: "Nothing is running" in client.get("/status").text)
    assert not nfo_path(sea).exists()


def test_finished_job_leaves_the_list_but_keeps_its_files(client, add_video, library):
    sea = add_video("Sea.mp4").resolve()
    client.post("/jobs/add", data={"library": str(library)})
    wait_for(lambda: "Described: 1" in client.get("/status").text)
    page = client.get("/video", params={"path": str(sea)}).text
    assert "How it was described" in page
    assert "The model is looking" in page

    client.post("/jobs/remove", data={"path": str(sea), "state": "done"})
    assert "Remove from the list" not in client.get("/status").text
    assert nfo_path(sea).exists()


def test_finished_jobs_and_the_last_error_can_be_cleared(client, add_video, library):
    sea = add_video("Sea.mp4").resolve()
    (library / "Broken.mp4").write_bytes(b"not a video")
    client.post("/jobs/add", data={"library": str(library)})
    wait_for(lambda: "Described: 1" in client.get("/status").text)
    assert "Last error" in client.get("/status").text

    status = client.post("/queue/clear").text

    assert "Nothing is running" in status
    for text in ("Described: 1", "Last error", "Remove from the list", "Clear the list"):
        assert text not in status
    assert nfo_path(sea).exists()


def test_new_job_asks_for_folders_when_only_some_are_wanted(client, library):
    answer = client.post("/jobs/add", data={"library": str(library), "scope": "folders"})

    assert "Choose at least one folder" in answer.text
