"""Threads behind the admin page: the queue worker, long single tasks and connection checks."""

import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from ..config import load_config
from ..jellyfin import Jellyfin, JellyfinError
from ..ollama import Ollama, OllamaError
from ..runner import Job, Runner
from ..store import Store
from ..text import message_of

CHECK_EVERY_SECONDS = 10


class Worker:
    """Runs the queue in its own thread."""

    def __init__(self, store: Store, on_finished: Callable[[Path], None]):
        self.runner = Runner(load_config(), store, say=lambda text: None)
        self.runner.on_finished = on_finished
        self._has_work = threading.Event()
        threading.Thread(target=self._loop, daemon=True).start()

    def add(self, jobs: list[Job]) -> int:
        added = self.runner.add(jobs)
        if added:
            self._has_work.set()
        return added

    def reload_config(self) -> None:
        """New settings count from the next video on."""
        self.runner.config = load_config()

    def _loop(self) -> None:
        while True:
            self._has_work.wait()
            self._has_work.clear()
            try:
                self.runner.run()
            except Exception as error:
                # The thread must survive, otherwise the queue would silently stand still.
                self.runner.progress.last_error = f"{type(error).__name__}: {error}"


class Task:
    """One long action with progress: a model download or a prompt test."""

    def __init__(self):
        self.is_running = False
        self.text = ""
        self.percent = 0
        self.error = ""
        self.result = None

    def start(self, work: Callable[["Task"], object]) -> bool:
        """False when the previous action is still running."""
        if self.is_running:
            return False
        self.is_running = True
        self.text = ""
        self.percent = 0
        self.error = ""
        self.result = None
        threading.Thread(target=self._run, args=(work,), daemon=True).start()
        return True

    def _run(self, work: Callable[["Task"], object]) -> None:
        try:
            self.result = work(self)
        except Exception as error:
            self.error = message_of(error)
        finally:
            self.is_running = False


@dataclass(frozen=True)
class ServerHealth:
    title: str
    is_up: bool


class Health:
    """Checks Ollama and Jellyfin from time to time, so that the page never waits for them."""

    def __init__(self):
        self.ollama_is_up = False
        self.loaded_models: list[str] = []
        self.servers: list[ServerHealth] = []
        self._check_now = threading.Event()
        threading.Thread(target=self._loop, daemon=True).start()

    def check_soon(self) -> None:
        self._check_now.set()

    def _loop(self) -> None:
        while True:
            self._check_ollama()
            self._check_jellyfin()
            self._check_now.wait(timeout=CHECK_EVERY_SECONDS)
            self._check_now.clear()

    def _check_ollama(self) -> None:
        try:
            self.loaded_models = Ollama(load_config().ollama.url).loaded_models()
            self.ollama_is_up = True
        except OllamaError:
            self.loaded_models = []
            self.ollama_is_up = False

    def _check_jellyfin(self) -> None:
        servers = []
        for server in load_config().jellyfin:
            try:
                Jellyfin(server.url, server.api_key).check()
                servers.append(ServerHealth(server.title, True))
            except JellyfinError:
                servers.append(ServerHealth(server.title, False))
        self.servers = servers
