"""Small client for the Ollama API."""

import base64
import contextlib
import http.client
import json
import re
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

from .network import Isolated, check_internet, is_isolated, open_url
from .text import Text, message_of

SHORT_TIMEOUT = 5
MEMORY_PROBLEM = re.compile(r"memory|context|exceed|too (?:large|long)|alloc", re.I)


class OllamaError(Exception):
    """Ollama is not available or could not answer."""


class OutOfMemory(OllamaError):
    """The request is too big for this computer: fewer frames may help."""


@dataclass(frozen=True)
class Model:
    name: str
    size_gb: float
    details: str


@dataclass(frozen=True)
class Answer:
    text: str
    # True when the model ran out of its answer limit
    was_cut: bool


class Ollama:
    def __init__(self, url: str, timeout: int = 1800):
        self.url = url.rstrip("/")
        self.timeout = timeout

    def is_up(self) -> bool:
        try:
            self._get("/api/version")
            return True
        except OllamaError:
            return False

    def models(self) -> list[Model]:
        models = []
        for item in self._get("/api/tags").get("models", []):
            details = item.get("details") or {}
            description = f"{details.get('parameter_size', '')} {details.get('quantization_level', '')}".strip()
            size_gb = round(item.get("size", 0) / 1e9, 1)
            models.append(Model(name=item["name"], size_gb=size_gb, details=description))
        return models

    def loaded_models(self) -> list[str]:
        return [item["name"] for item in self._get("/api/ps").get("models", [])]

    def has_model(self, name: str) -> bool:
        names = [model.name for model in self.models()]
        return name in names or f"{name}:latest" in names

    def can_see(self, name: str) -> bool:
        """False only when Ollama says for sure that the model has no vision."""
        capabilities = self._post("/api/show", {"model": name}, SHORT_TIMEOUT).get("capabilities")
        return capabilities is None or "vision" in capabilities

    def is_in_cloud(self, name: str) -> bool:
        """Ollama can pass the frames on to a model on its own servers. Such a model looks like a local one."""
        if name.endswith("cloud"):
            return True
        return bool(self._post("/api/show", {"model": name}, SHORT_TIMEOUT).get("remote_host"))

    def pull(self, name: str) -> Iterator[tuple[str, int]]:
        """Downloads a model. Yields (what happens now, percent)."""
        try:
            check_internet()
        except Isolated as error:
            raise OllamaError(message_of(error)) from error
        request = self._request("/api/pull", {"model": name})
        try:
            with open_url(request, self.timeout) as response:
                for line in response:
                    event = json.loads(line)
                    if event.get("error"):
                        raise OllamaError(event["error"])
                    total = event.get("total") or 0
                    percent = 100 * event.get("completed", 0) // total if total else 0
                    yield event.get("status", ""), percent
        except (urllib.error.URLError, TimeoutError) as error:
            raise OllamaError(self._explain(error)) from error

    def delete(self, name: str) -> None:
        """Removes a downloaded model from the disk of Ollama."""
        body = json.dumps({"model": name}).encode()
        headers = {"Content-Type": "application/json"}
        self._send(urllib.request.Request(f"{self.url}/api/delete", data=body, headers=headers, method="DELETE"))

    def ask(
        self,
        model: str,
        prompt: str,
        images: list[Path],
        schema: dict,
        context: int,
        answer_limit: int,
        repeat_penalty: float = 1.1,
        on_text: Callable[[str], None] = lambda text: None,
    ) -> Answer:
        """on_text gets everything the model has written so far, after every word."""
        if is_isolated() and self.is_in_cloud(model):
            raise OllamaError(
                Text("{model} runs in the cloud, and the program is isolated from the internet", model=model)
            )
        body = {
            "model": model,
            "prompt": prompt,
            "images": [base64.b64encode(image.read_bytes()).decode() for image in images],
            "format": schema,
            "stream": True,
            # Thinking aloud takes minutes and would use up the space for the answer
            "think": False,
            "options": {
                "temperature": 0.3,
                "num_ctx": context,
                "num_predict": answer_limit,
                "repeat_penalty": repeat_penalty,
            },
        }
        text = ""
        reason = ""
        for part in self._read_lines(self._request("/api/generate", body)):
            text += part.get("response", "")
            reason = part.get("done_reason", reason)
            on_text(text)
        return Answer(text=text, was_cut=reason == "length")

    def _read_lines(self, request: urllib.request.Request) -> Iterator[dict]:
        """An answer that comes in many small pieces, one JSON on a line."""
        with self._clear_errors(), open_url(request, self.timeout) as response:
            for line in response:
                part = json.loads(line)
                if part.get("error"):
                    raise error_of(part["error"])
                yield part

    def _get(self, path: str) -> dict:
        return self._send(urllib.request.Request(self.url + path), SHORT_TIMEOUT)

    def _post(self, path: str, body: dict, timeout: int) -> dict:
        return self._send(self._request(path, body), timeout)

    def _request(self, path: str, body: dict) -> urllib.request.Request:
        data = json.dumps(body).encode()
        return urllib.request.Request(self.url + path, data=data, headers={"Content-Type": "application/json"})

    def _send(self, request: urllib.request.Request, timeout: int = SHORT_TIMEOUT) -> dict:
        with self._clear_errors(), open_url(request, timeout) as response:
            # Ollama answers a deletion with an empty page
            return json.loads(response.read() or b"{}")

    @contextlib.contextmanager
    def _clear_errors(self) -> Iterator[None]:
        try:
            yield
        except urllib.error.HTTPError as error:
            raise error_of(self._explain(error)) from error
        except (OSError, ValueError, http.client.HTTPException) as error:
            raise OllamaError(self._explain(error)) from error

    def _explain(self, error: Exception) -> str:
        if isinstance(error, urllib.error.HTTPError):
            try:
                details = json.loads(error.read()).get("error", "")
            except ValueError:
                details = ""
            return Text("Ollama answered {code}: {reason}", code=error.code, reason=details or error.reason)
        if isinstance(error, Isolated):
            return message_of(error)
        if isinstance(error, TimeoutError):
            return Text("Ollama did not answer in time")
        return Text("Ollama does not answer at {url}", url=self.url)


def error_of(message: str) -> OllamaError:
    if MEMORY_PROBLEM.search(message):
        return OutOfMemory(message)
    return OllamaError(message)
