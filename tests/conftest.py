"""Fake Ollama and Jellyfin servers and small generated videos. The tests need ffmpeg, but no model and no network."""

import json
import os
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from jellyfin_vision_tagger.config import Config
from jellyfin_vision_tagger.store import Store

ENVIRONMENT = ("OLLAMA_URL", "JELLYFIN_URL", "JELLYFIN_API_KEY", "JVT_HOST", "JVT_PASSWORD", "JVT_ISOLATED")
# A thread of the admin page may live longer than its test. It must not reach the real settings either.
os.environ["JVT_HOME"] = tempfile.mkdtemp(prefix="jvt_tests_")

STORY = {
    "people": ["A person behind the camera"],
    "scenes": ["0-1: Colour bars appear"],
    "title": "Colour bars",
    "tagline": "A test pattern.",
    "plot": "Colour bars fill the screen. A counter runs in the corner.",
    "genres": ["Test"],
    "tags": ["pattern", "counter"],
    "best_frames": [2, 1, 0],
}
NOTES = {
    "people": [{"label": "A", "description": "Tall man in a green coat"}],
    "frames": [
        {"number": 0, "who": [], "place": "studio", "action": "bars are shown", "change": "none", "text": ""},
        {"number": 1, "who": ["A"], "place": "same", "action": "A comes in", "change": "A is new", "text": ""},
    ],
    "search_words": "Colour bars",
    "best_frames": [1],
}


class FakeServer:
    """Answers with what the test put into it and remembers every request."""

    def __init__(self):
        self.requests: list[tuple[str, str, dict]] = []
        self.lock = threading.Lock()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.reply("GET", {})

            def do_POST(self):
                self.reply("POST", self.read_body())

            def do_DELETE(self):
                self.reply("DELETE", self.read_body())

            def read_body(self) -> dict:
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                is_json = self.headers.get("Content-Type") == "application/json"
                return json.loads(body) if is_json else {}

            def reply(self, method: str, body: dict):
                fake.think(self.path)
                with fake.lock:
                    fake.requests.append((method, self.path, body))
                    status, answer = fake.answer(method, self.path, body, self.headers)
                data = answer if isinstance(answer, bytes) else json.dumps(answer).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *_):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()

    def answer(self, method: str, path: str, body: dict, headers) -> tuple[int, dict | list | bytes]:
        raise NotImplementedError

    def think(self, path: str) -> None:
        """A place to be slow without holding up other requests."""

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class FakeOllama(FakeServer):
    def __init__(self):
        super().__init__()
        self.models = ["see:4b", "write:8b"]
        # Texts for the next questions. When the list is empty the answer fits the question.
        self.next_answers: list[str] = []
        self.next_errors: list[str] = []
        # Cleared by a test that needs a model that thinks for a long time
        self.may_answer = threading.Event()
        self.may_answer.set()

    def think(self, path):
        if path == "/api/generate":
            self.may_answer.wait(timeout=20)

    def answer(self, method, path, body, headers):
        if path == "/api/version":
            return 200, {"version": "0.0.0"}
        if path == "/api/tags":
            return 200, {"models": [{"name": name, "size": 3_300_000_000} for name in self.models]}
        if path == "/api/ps":
            return 200, {"models": [{"name": "see:4b"}]}
        if path == "/api/show":
            return 200, {"capabilities": ["vision"] if body["model"].startswith("see") else ["completion"]}
        if path == "/api/delete":
            if body["model"] not in self.models:
                return 404, {"error": "model not found"}
            self.models.remove(body["model"])
            return 200, b""
        if path == "/api/pull":
            self.models.append(body["model"])
            return 200, {"status": "success", "total": 10, "completed": 10}
        if self.next_errors:
            return 500, {"error": self.next_errors.pop(0)}
        if self.next_answers:
            return 200, {"response": self.next_answers.pop(0), "done_reason": "stop"}
        is_notes = "frames" in body["format"]["properties"]
        return 200, {"response": json.dumps(NOTES if is_notes else STORY), "done_reason": "stop"}

    def questions(self) -> list[dict]:
        return [body for _, path, body in self.requests if path == "/api/generate"]


class FakeJellyfin(FakeServer):
    KEY = "test-key"

    def __init__(self):
        super().__init__()
        self.items: list[dict] = []
        self.scans = 0

    def answer(self, method, path, body, headers):
        if headers.get("Authorization") != f'MediaBrowser Token="{self.KEY}"':
            return 401, {}
        if path == "/System/Info":
            return 200, {"ServerName": "Home", "Version": "10.11.0"}
        if path == "/Library/VirtualFolders":
            return 200, [{"ItemId": "1", "Name": "Trips", "Locations": ["/media/Trips"], "CollectionType": "movies"}]
        if path == "/Library/Refresh":
            self.scans += 1
            return 204, b""
        if path == "/ScheduledTasks":
            result = {"EndTimeUtc": str(self.scans)}
            return 200, [{"Key": "RefreshLibrary", "State": "Idle", "LastExecutionResult": result}]
        if path == "/Users":
            return 200, [{"Id": "admin"}]
        if method == "GET" and path.endswith("?userId=admin"):
            return 200, {"Id": path.split("/")[2].split("?")[0], "Name": "Old", "IndexNumber": 1, "Tags": ["mine"]}
        if path.startswith("/Items?"):
            wanted = "Episode" if "Episode" in path else "Folder"
            return 200, {"Items": [item for item in self.items if item["Kind"] == wanted]}
        return 204, b""

    def refreshed(self) -> list[str]:
        return [path.split("/")[2] for method, path, _ in self.requests if "/Refresh?" in path]


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch) -> Path:
    """No test may touch the real settings."""
    for name in ENVIRONMENT:
        monkeypatch.delenv(name, raising=False)
    folder = tmp_path / "home"
    monkeypatch.setenv("JVT_HOME", str(folder))
    return folder


@pytest.fixture
def ollama():
    server = FakeOllama()
    yield server
    server.close()


@pytest.fixture
def jellyfin(monkeypatch):
    monkeypatch.setattr("jellyfin_vision_tagger.jellyfin.SCAN_CHECK_SECONDS", 0.01)
    server = FakeJellyfin()
    yield server
    server.close()


@pytest.fixture
def config(ollama) -> Config:
    config = Config()
    config.ollama.url = ollama.url
    config.ollama.vision_model = "see:4b"
    config.frames.count = 4
    config.frames.width = 160
    return config


@pytest.fixture
def store(home) -> Store:
    return Store()


@pytest.fixture(scope="session")
def sample_video(tmp_path_factory) -> Path:
    """Three seconds with sound and a recording date: one second of bars, then two seconds of another picture."""
    path = tmp_path_factory.mktemp("sample") / "sample.mp4"
    filters = "testsrc=s=320x180:r=10:d=1[a];color=red:s=320x180:r=10:d=2[b];[a][b]concat=n=2:v=1[v]"
    command = ["ffmpeg", "-v", "error", "-filter_complex", filters, "-f", "lavfi", "-i", "sine=d=3"]
    command += ["-map", "[v]", "-map", "0:a", "-g", "5", "-pix_fmt", "yuv420p"]
    command += ["-metadata", "creation_time=2024-07-15T10:00:00Z", str(path)]
    subprocess.run(command, check=True)
    return path


@pytest.fixture
def add_video(tmp_path, sample_video):
    """add_video("Trips/Sea.mp4") puts a video into the library folder."""

    def add(name: str) -> Path:
        path = tmp_path / "library" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(sample_video.read_bytes())
        return path

    return add


@pytest.fixture
def library(tmp_path) -> Path:
    folder = tmp_path / "library"
    folder.mkdir(exist_ok=True)
    return folder
