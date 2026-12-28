"""One settings file, shared by the command line and the admin page.

The file lives outside the repository: ~/.config/jellyfin-vision-tagger/config.toml.
JVT_HOME moves the whole folder (Docker uses /config).
"""

import dataclasses
import functools
import hashlib
import hmac
import os
import secrets
import threading
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

import tomli_w

CONFIG_NAME = "config.toml"
OWNER_ONLY = 0o600
PASSWORD_ROUNDS = 300_000
REPLACE_TRIES = 20
REPLACE_PAUSE_SECONDS = 0.05
DEFAULT_JELLYFIN = "http://127.0.0.1:8096"
FROM_ENVIRONMENT = "environment"
password_lock = threading.Lock()


@dataclass
class OllamaSettings:
    url: str = "http://127.0.0.1:11434"
    vision_model: str = "qwen3-vl:8b-instruct"
    # Writes the story in the second pass. Empty means: use the vision model.
    writer_model: str = ""
    # Used by the "max" preset. Empty means: use the vision model.
    big_model: str = ""
    context: int = 20480
    timeout_seconds: int = 1800


@dataclass
class FrameSettings:
    count: int = 12
    # "uniform" or "scenes"
    method: str = "uniform"
    # A third of the frames comes from the first quarter: there the people and the place are introduced
    dense_start: bool = True
    skip_start_percent: int = 3
    skip_end_percent: int = 5
    # Models resize every frame to their own size, so a smaller one loses details and saves no time
    width: int = 1280
    two_pass: bool = False


@dataclass
class OutputSettings:
    language: str = "English"
    images: bool = True
    folder_covers: bool = True
    # "folder" puts videos of one folder into one Jellyfin collection, "none" does not
    collection: str = "folder"
    use_folder_names: bool = True
    prompt_set: str = "default"


@dataclass
class SpeechSettings:
    enabled: bool = False
    model: str = "small"


@dataclass
class LookupSettings:
    # Off by default: the words of a search leave this computer
    enabled: bool = False
    # Language code of Wikipedia, for example "uk"
    wikipedia: str = "en"
    # Optional key of themoviedb.org
    tmdb_key: str = ""


@dataclass
class NetworkSettings:
    # Nothing goes to the internet: no search, no downloads, only Ollama and Jellyfin in the own network
    isolated: bool = False


@dataclass
class JellyfinServer:
    # Made by the program, tells the servers apart
    id: str = ""
    name: str = ""
    url: str = ""
    api_key: str = ""
    rescan_after: bool = True

    @property
    def title(self) -> str:
        return self.name or urlsplit(self.url).netloc or self.url


@dataclass
class DownloadSettings:
    folder: str = ""


@dataclass
class WebSettings:
    host: str = "127.0.0.1"
    port: int = 8099
    password_hash: str = ""


@dataclass
class Library:
    path: str
    name: str = ""
    # One of library.KINDS, "auto" finds series by episode numbers
    kind: str = "auto"


@dataclass
class Config:
    ollama: OllamaSettings = field(default_factory=OllamaSettings)
    frames: FrameSettings = field(default_factory=FrameSettings)
    output: OutputSettings = field(default_factory=OutputSettings)
    speech: SpeechSettings = field(default_factory=SpeechSettings)
    lookup: LookupSettings = field(default_factory=LookupSettings)
    network: NetworkSettings = field(default_factory=NetworkSettings)
    jellyfin: list[JellyfinServer] = field(default_factory=list)
    download: DownloadSettings = field(default_factory=DownloadSettings)
    web: WebSettings = field(default_factory=WebSettings)
    libraries: list[Library] = field(default_factory=list)


@dataclass(frozen=True)
class Preset:
    frames: int
    width: int
    context: int
    two_pass: bool
    use_big_model: bool


# Qwen3-VL needs about 1100 tokens for one frame. The context also holds the prompt, the speech and the answer.
PRESETS = {
    "fast": Preset(frames=6, width=1280, context=12288, two_pass=False, use_big_model=False),
    "normal": Preset(frames=12, width=1280, context=20480, two_pass=False, use_big_model=False),
    "max": Preset(frames=20, width=1280, context=32768, two_pass=True, use_big_model=True),
}


def home_folder() -> Path:
    custom_home = os.environ.get("JVT_HOME")
    if custom_home:
        return Path(custom_home).expanduser()
    return Path.home() / ".config" / "jellyfin-vision-tagger"


def config_path() -> Path:
    return home_folder() / CONFIG_NAME


def load_config() -> Config:
    """Settings for work: the file, then environment variables on top."""
    config = load_saved_config()
    apply_environment(config)
    return config


def load_saved_config() -> Config:
    """Settings exactly as saved. Use this one before saving, so that environment values stay out of the file."""
    config = Config()
    path = config_path()
    if not path.exists():
        return config

    saved = tomllib.loads(path.read_text(encoding="utf-8"))
    for section_name, saved_section in saved.items():
        if section_name == "libraries":
            config.libraries = [Library(**keep_known_keys(Library, item)) for item in saved_section]
        elif section_name == "jellyfin":
            config.jellyfin = read_servers(saved_section)
        elif hasattr(config, section_name):
            section = getattr(config, section_name)
            for key, value in keep_known_keys(type(section), saved_section).items():
                setattr(section, key, value)
    return config


def read_servers(saved: list[dict] | dict) -> list[JellyfinServer]:
    """[[jellyfin]] for each server. A single [jellyfin] section works too."""
    sections = [saved] if isinstance(saved, dict) else saved
    servers = []
    for section in sections:
        server = JellyfinServer(**keep_known_keys(JellyfinServer, section))
        if not server.url or not server.api_key:
            continue
        # A server written by hand has no id. The same address must give the same id each time.
        server.id = server.id or hashlib.sha256(server.url.encode()).hexdigest()[:8]
        servers.append(server)
    return servers


def keep_known_keys(settings_class: type, values: dict) -> dict:
    """An old or hand-edited file may hold unknown keys: they are ignored."""
    known_keys = {item.name for item in dataclasses.fields(settings_class)}
    return {key: value for key, value in values.items() if key in known_keys}


def apply_environment(config: Config) -> None:
    config.ollama.url = os.environ.get("OLLAMA_URL") or config.ollama.url
    config.jellyfin = servers_of_environment() + config.jellyfin
    config.network.isolated = is_isolated_by_environment() or config.network.isolated
    config.web.host = os.environ.get("JVT_HOST") or config.web.host
    password = os.environ.get("JVT_PASSWORD")
    if password:
        # Two threads that ask at the same moment must get the same hash
        with password_lock:
            config.web.password_hash = hash_of_environment_password(password)


def servers_of_environment() -> list[JellyfinServer]:
    """One server can come from the environment, more of them from the settings file."""
    api_key = os.environ.get("JELLYFIN_API_KEY")
    if not api_key:
        return []
    url = os.environ.get("JELLYFIN_URL") or DEFAULT_JELLYFIN
    return [JellyfinServer(id=FROM_ENVIRONMENT, url=url.rstrip("/"), api_key=api_key)]


def new_server_id() -> str:
    return secrets.token_hex(4)


def is_isolated_by_environment() -> bool:
    return os.environ.get("JVT_ISOLATED", "").lower() in ("1", "true", "yes", "on")


def save_config(config: Config) -> None:
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    text = tomli_w.dumps(dataclasses.asdict(config))

    # The file holds the Jellyfin keys, so it is private from the first byte.
    draft = path.with_suffix(".tmp")
    draft.unlink(missing_ok=True)
    descriptor = os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_EXCL, OWNER_ONLY)
    with os.fdopen(descriptor, "w", encoding="utf-8") as file:
        file.write(text)
    replace_file(draft, path)


def replace_file(draft: Path, target: Path) -> None:
    """Windows refuses while another thread is reading the old file, which takes only a moment."""
    for _ in range(REPLACE_TRIES - 1):
        try:
            draft.replace(target)
            return
        except PermissionError:
            time.sleep(REPLACE_PAUSE_SECONDS)
    draft.replace(target)


def apply_preset(config: Config, name: str) -> None:
    preset = PRESETS[name]
    config.frames.count = preset.frames
    config.frames.width = preset.width
    config.frames.two_pass = preset.two_pass
    config.ollama.context = preset.context
    if preset.use_big_model and config.ollama.big_model:
        config.ollama.vision_model = config.ollama.big_model


def matching_preset(config: Config) -> str:
    """Name of the preset that equals the current frame settings, or an empty string."""
    for name, preset in PRESETS.items():
        same_frames = config.frames.count == preset.frames and config.frames.width == preset.width
        same_passes = config.frames.two_pass == preset.two_pass
        if same_frames and same_passes and config.ollama.context == preset.context:
            return name
    return ""


@functools.lru_cache(maxsize=1)
def hash_of_environment_password(password: str) -> str:
    """Hashing is slow on purpose, and the settings are read for every request: so it is done once."""
    return hash_password(password)


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), PASSWORD_ROUNDS)
    return f"{salt}${digest.hex()}"


def password_matches(password: str, password_hash: str) -> bool:
    if "$" not in password_hash:
        return False
    salt, expected = password_hash.split("$", 1)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), PASSWORD_ROUNDS)
    return hmac.compare_digest(digest.hex(), expected)
