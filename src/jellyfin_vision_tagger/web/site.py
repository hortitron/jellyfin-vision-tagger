"""What all pages share: the queue, the list of videos, translations and the frame of the page."""

import functools
import math
from dataclasses import dataclass
from pathlib import Path

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from markupsafe import Markup

from .. import __version__
from ..config import Config, is_isolated_by_environment, load_config, save_config
from ..describe import FIRST_PASS, LOOKING, SECOND_PASS
from ..forecast import readable_time
from ..library import clean_name, find_episode
from ..nfo import FOREIGN, MISSING
from ..ollama import Ollama, OllamaError
from ..runner import IDLE, library_of
from ..steps import readable
from ..store import Store
from .background import Health, Task, Worker
from .i18n import LANGUAGES, choose_language, translate
from .index import Entry, LibraryIndex

FOLDER = Path(__file__).parent
# Up to this number of videos the list on the left shows all folders open.
MOST_OPEN = 80
# The jobs on the left are a glance, not a second list.
WAITING_JOBS_SHOWN = 4
FINISHED_JOBS_SHOWN = 4
# Results of removed libraries are skipped, so a few more are read.
RESULTS_READ = 40

# A link or form that opens another page: only the middle and the marks in the list change, the list keeps its place.
OPENS_PAGE = Markup(
    'hx-boost="true" hx-target="#desk" hx-select="#desk" hx-select-oob="#list,#sections"'
    ' hx-swap="outerHTML show:window:top"'
)
# For links inside the status: it may be drawn again while the new page is loading,
# so they need nothing from around them.
STANDS_ALONE = Markup('hx-push-url="true" hx-include="unset"')
SENDS_FORM = OPENS_PAGE + Markup(' hx-push-url="false" method="post"')


@dataclass(frozen=True)
class JobLine:
    """One line of the jobs on the left."""

    video: Path
    name: str
    # waiting, done, refused or failed
    state: str
    time_spent: str = ""
    message: str = ""


class Site:
    def __init__(self):
        self.store = Store()
        self.index = LibraryIndex()
        self.worker = Worker(self.store, self.index.update)
        self.health = Health()
        self.model_download = Task()
        self.prompt_test = Task()
        self.templates = Jinja2Templates(directory=FOLDER / "templates")
        self.templates.env.globals.update(
            opens_page=OPENS_PAGE,
            sends_form=SENDS_FORM,
            stands_alone=STANDS_ALONE,
            languages=LANGUAGES,
            readable_time=readable_time,
            readable=readable,
            model_steps=(LOOKING, FIRST_PASS, SECOND_PASS),
        )

    def page(self, request: Request, template: str, /, selected: Path | None = None, **values) -> HTMLResponse:
        """A whole page with the list on the left."""
        values = {"section": "", "message": "", "error": "", **values}
        return self.part(request, template, **values, **self.list_values(selected), **self.status_values())

    def part(self, request: Request, template: str, /, **values) -> HTMLResponse:
        """A piece of a page."""
        language = choose_language(request)
        values["language_code"] = language
        values["t"] = functools.partial(translate, language)
        values["version"] = __version__
        return self.templates.TemplateResponse(request, template, values)

    def notice(self, request: Request, text: str, is_error: bool = False) -> HTMLResponse:
        return self.part(request, "message.html", text=text, is_error=is_error)

    def save(self, config: Config) -> None:
        save_config(config)
        self.worker.reload_config()
        self.health.check_soon()

    # ---- the list ----

    def list_values(self, selected: Path | None) -> dict:
        groups = self.index.groups()
        count = sum(len(group.entries) for group in groups)
        waiting = {job.video for job in self.worker.runner.waiting_jobs()}
        problems = {result.path: result.status for result in self.store.problems()}

        def state_of(entry: Entry) -> str:
            return self.state_of(entry, waiting, problems)

        return {
            "groups": groups,
            "selected": selected,
            "all_open": count <= MOST_OPEN,
            "video_count": count,
            "described_count": sum(1 for group in groups for entry in group.entries if entry.owner != MISSING),
            "index_is_ready": self.index.is_ready,
            "has_libraries": bool(load_config().libraries),
            "state_of": state_of,
        }

    def state_of(self, entry: Entry, waiting: set[Path], problems: dict[Path, str]) -> str:
        """now, waiting, refused, failed, new, other, edited or done."""
        if entry.video == self.worker.runner.progress.path:
            return "now"
        if entry.video in waiting:
            return "waiting"
        if entry.video in problems:
            return problems[entry.video]
        if entry.owner == MISSING:
            return "new"
        if entry.owner == FOREIGN:
            return "other"
        return "edited" if entry.is_edited else "done"

    # ---- the status ----

    def status_values(self) -> dict:
        config = load_config()
        runner = self.worker.runner
        progress = runner.progress
        in_work = progress.waiting + (1 if progress.path else 0)
        seconds_left = runner.seconds_left() if in_work else None
        # Steps of ten seconds: a page redrawn every second would lose clicks.
        time_left = readable_time(math.ceil(seconds_left / 10) * 10) if seconds_left else ""
        finished = progress.done + progress.refused + progress.failed
        total = finished + in_work
        state = runner.current_state()
        # Changes whenever something on the page should be drawn again
        step_count = len(progress.steps.all)
        token = f"{self.index.version}.{state}.{step_count}.{progress.waiting}.{finished}"
        return {
            "progress": progress,
            "current_name": job_name(progress.path) if progress.path else "",
            "state": state,
            "breaking_off": state != IDLE and runner.is_breaking_off(),
            "finished": finished,
            "total": total,
            "time_left": time_left,
            "waiting_jobs": self.waiting_jobs(),
            "finished_jobs": self.finished_jobs(config),
            "download": self.model_download,
            "health": self.health,
            "vision_model": config.ollama.vision_model,
            "isolated": config.network.isolated,
            "isolated_by_environment": is_isolated_by_environment(),
            "token": token,
        }

    def clear_finished(self) -> None:
        self.store.clear_recent()
        self.worker.runner.forget_outcome()

    def waiting_jobs(self) -> list[JobLine]:
        jobs = self.worker.runner.waiting_jobs()
        return [JobLine(job.video, job_name(job.video), "waiting") for job in jobs[:WAITING_JOBS_SHOWN]]

    def finished_jobs(self, config: Config) -> list[JobLine]:
        lines = []
        for result in self.store.recent(RESULTS_READ):
            if library_of(result.path, config) is None:
                continue
            time_spent = readable_time(result.seconds)
            lines.append(JobLine(result.path, job_name(result.path), result.status, time_spent, result.message))
        return lines[:FINISHED_JOBS_SHOWN]

    def model_names(self) -> list[str]:
        try:
            return [model.name for model in Ollama(load_config().ollama.url).models()]
        except OllamaError:
            return []


def job_name(video: Path) -> str:
    """Jobs of several series stand together, so an episode carries the name of its series."""
    episode = find_episode(video)
    if episode:
        return f"{episode.show} S{episode.season:02d}E{episode.number:02d}"
    return clean_name(video.stem) or video.stem


def allowed_path(path: str) -> Path:
    """The page may only work inside connected libraries."""
    resolved = Path(path).resolve()
    if not resolved.exists() or library_of(resolved, load_config()) is None:
        raise HTTPException(404, "This path is not in a connected library")
    return resolved


def mask(key: str) -> str:
    return f"\u2022\u2022\u2022\u2022{key[-4:]}" if len(key) > 8 else "\u2022" * len(key)
