"""The engine. The command line and the admin page both work through this file.

Runner takes videos from a queue one by one:
probe -> frames -> speech (optional) -> model -> NFO -> pictures.
When the queue is empty it updates series, folder covers and Jellyfin.
"""

import copy
import threading
import time
from collections import Counter, deque
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import stopping, storyboard
from .artwork import write_folder_covers, write_video_pictures
from .config import Config, JellyfinServer, Library, apply_preset
from .describe import FIRST_PASS, LOOKING, SECOND_PASS, BadAnswer, Describer, Description, ModelRefused, clock
from .facts import collect_facts, describe_found, read_site_info, recording_date, search_words
from .forecast import make_forecast
from .jellyfin import Jellyfin, JellyfinError
from .library import Episode, clean_name, find_episode
from .lookup import look_up
from .media import Frame, MediaError, MediaInfo, extract_frames, read_info
from .nfo import FOREIGN, MISSING, NfoData, episode_nfo, movie_nfo, nfo_path, read_state, write_file
from .ollama import Ollama, OllamaError
from .series import update_series
from .speech import SpeechError, SpeechReader
from .steps import Step, Steps
from .store import DONE, FAILED, REFUSED, Result, Store
from .temporary import temporary_folder
from .text import Text, message_of

IDLE = "idle"
RUNNING = "running"
PAUSED = "paused"
STOPPING = "stopping"
# A video that was broken off. It is not remembered: it is as new as before.
STOPPED = "stopped"
# Videos whose steps can still be looked at after they are done
REMEMBERED_STEPS = 50
# The forecast follows the last videos, so it corrects itself quickly
REMEMBERED_TIMES = 3
# Stands for the video when only the settings of jobs are compared
NO_VIDEO = Path()

# Percent of one video at the start of each stage. The model takes most of the time.
STAGES = {
    "Reading the video": 0,
    "Taking frames": 5,
    "Listening to speech": 15,
    "Searching outside": 22,
    LOOKING: 25,
    FIRST_PASS: 25,
    SECOND_PASS: 75,
    "Writing NFO and pictures": 95,
}


@dataclass(frozen=True)
class JobSettings:
    """What was chosen for one job. Empty means: as in the settings of the program."""

    preset: str = ""
    prompt_set: str = ""
    language: str = ""
    speech: bool | None = None
    speech_model: str = ""


@dataclass(frozen=True)
class Job:
    video: Path
    # The folder the user asked for: names above it are not shown to the model
    root: Path
    # Set for "repeat with another model"
    model: str = ""
    # An NFO made by somebody else is replaced only when the user asked for it
    overwrite_foreign: bool = False
    # Search on Wikipedia and TMDb for this video. None means: as in the settings
    search: bool | None = None
    settings: JobSettings = JobSettings()


@dataclass(frozen=True)
class Draft:
    """Everything that is ready to be written, but not written yet."""

    video: Path
    description: Description
    nfo_text: str
    is_episode: bool
    frame_count: int


@dataclass
class Progress:
    state: str = IDLE
    video: str = ""
    path: Path | None = None
    job: "Job | None" = None
    started_at: float = 0
    steps: Steps = field(default_factory=Steps)
    done: int = 0
    refused: int = 0
    failed: int = 0
    waiting: int = 0
    last_error: str = ""
    # Name of the video or series with the last error
    last_error_about: str = ""
    # What happens after the videos: series, covers, Jellyfin
    note: str = ""
    server_notes: list["ServerNote"] = field(default_factory=list)

    @property
    def stage(self) -> str:
        return self.steps.current.name if self.steps.current else ""

    @property
    def percent(self) -> int:
        return STAGES.get(self.stage, 0)


@dataclass(frozen=True)
class ServerNote:
    """What one Jellyfin server did with the new data."""

    server: str
    text: str


@dataclass(frozen=True)
class WorkRules:
    """Which videos need work."""

    redo: bool = False
    redo_other_model: bool = False
    overwrite_foreign: bool = False


@dataclass
class Batch:
    """What was done since the queue was last empty."""

    roots: set[Path] = field(default_factory=set)
    # Every series with the last job that changed it: the series is described with the same settings
    shows: dict[Path, Job] = field(default_factory=dict)
    videos: list[Path] = field(default_factory=list)


def needs_work(video: Path, rules: WorkRules, model: str) -> bool:
    state = read_state(nfo_path(video))
    if state.owner == MISSING:
        return True
    if state.owner == FOREIGN:
        return rules.overwrite_foreign
    if state.is_edited:
        return rules.overwrite_foreign
    if rules.redo:
        return True
    return rules.redo_other_model and model not in state.model.split(" + ")


def library_of(video: Path, config: Config) -> Library | None:
    """The library with the longest path that holds the video."""
    closest = None
    for library in config.libraries:
        if video.is_relative_to(library.path) and (closest is None or len(library.path) > len(closest.path)):
            closest = library
    return closest


def kind_of(video: Path, episode: Episode | None, config: Config) -> str:
    library = library_of(video, config)
    if library and library.kind != "auto":
        return library.kind
    return "series" if episode else "general"


def config_for(job: Job, common: Config) -> Config:
    """The settings of the program with the choices of this job on top."""
    config = copy.deepcopy(common)
    chosen = job.settings
    # The preset comes first: it may bring a model of its own, and a chosen model is more important.
    if chosen.preset:
        apply_preset(config, chosen.preset)
    if job.model:
        config.ollama.vision_model = job.model
    if job.search is not None:
        config.lookup.enabled = job.search
    if chosen.prompt_set:
        config.output.prompt_set = chosen.prompt_set
    if chosen.language:
        config.output.language = chosen.language
    if chosen.speech is not None:
        config.speech.enabled = chosen.speech
    if chosen.speech_model:
        config.speech.model = chosen.speech_model
    return config


class Runner:
    def __init__(self, config: Config, store: Store, say: Callable[[str], None] = print):
        self.config = config
        self.store = store
        self.say = say
        # Called after every video, the admin page updates its list here
        self.on_finished: Callable[[Path], None] = lambda video: None
        self.progress = Progress()
        self._queue: deque[Job] = deque()
        self._batch = Batch()
        self._speech: SpeechReader | None = None
        self._lock = threading.Lock()
        self._may_run = threading.Event()
        self._may_run.set()
        self._stop_asked = False
        self._stop_now_asked = False
        self._finished_steps: dict[Path, Steps] = {}
        # Breaks off the video that is in work
        self._switch = stopping.Switch()
        # How long the last videos took, for every choice of settings
        self._times: dict[tuple, list[float]] = {}

    # ---- queue and buttons ----

    def add(self, jobs: list[Job]) -> int:
        """Adds videos that are not waiting yet. Returns how many were added."""
        with self._lock:
            waiting = {job.video for job in self._queue}
            new_jobs = [job for job in jobs if job.video not in waiting]
            self._queue.extend(new_jobs)
            self.progress.waiting = len(self._queue)
            if new_jobs:
                # New work after a stop: the user wants to go on
                self._stop_asked = False
                self._stop_now_asked = False
        return len(new_jobs)

    def waiting_jobs(self) -> list[Job]:
        with self._lock:
            return list(self._queue)

    def pause(self) -> None:
        """The current video is finished first: a request to the model cannot be frozen."""
        self._may_run.clear()

    def resume(self) -> None:
        self._may_run.set()

    def stop_after_current(self) -> None:
        with self._lock:
            self._queue.clear()
            self.progress.waiting = 0
            self._stop_asked = True
        self._may_run.set()

    def stop_now(self) -> None:
        """Drops the queue and the video in work. Nothing is written for it."""
        self.stop_after_current()
        with self._lock:
            self._stop_now_asked = True
            switch = self._switch
        switch.press()

    def remove_waiting(self, video: Path) -> None:
        with self._lock:
            self._queue = deque(job for job in self._queue if job.video != video)
            self.progress.waiting = len(self._queue)

    def remove_current(self, video: Path) -> None:
        """Drops this video and goes on with the next one."""
        with self._lock:
            # The page may be a second late, and another video must not suffer.
            is_in_work = self.progress.path == video
            switch = self._switch
        if is_in_work:
            switch.press()

    def steps_ahead(self, video: Path) -> list[str]:
        return self.progress.steps.ahead if self.progress.path == video else []

    def steps_of(self, video: Path) -> list[Step]:
        """What is being done with this video, or what was done since the program started."""
        if self.progress.path == video:
            return self.progress.steps.all
        steps = self._finished_steps.get(video)
        return steps.all if steps else []

    def _remember_steps(self, video: Path) -> None:
        self.progress.steps.finish()
        self._finished_steps.pop(video, None)
        self._finished_steps[video] = self.progress.steps
        if len(self._finished_steps) > REMEMBERED_STEPS:
            oldest = next(iter(self._finished_steps))
            del self._finished_steps[oldest]

    def forget_outcome(self) -> None:
        """The user has read the result of the last job and does not want to see it any more."""
        if self.progress.state == IDLE:
            self.progress = Progress()
        else:
            self.forget_error(self.progress.last_error_about)

    def forget_error(self, about: str) -> None:
        if self.progress.last_error_about == about:
            self.progress.last_error = ""
            self.progress.last_error_about = ""

    def seconds_left(self) -> float | None:
        """None while the speed of a chosen model is not known yet."""
        with self._lock:
            jobs = list(self._queue)
            current = self.progress.job
            started_at = self.progress.started_at
        total = 0.0
        for job, count in Counter(replace(job, video=NO_VIDEO, root=NO_VIDEO) for job in jobs).items():
            seconds = self._usual_seconds(job)
            if seconds is None:
                return None
            total += seconds * count
        if current:
            seconds = self._usual_seconds(current)
            if seconds is None:
                return None
            total += max(seconds - (time.monotonic() - started_at), 0)
        return total

    def _usual_seconds(self, job: Job) -> float | None:
        """The last videos with these settings know it best, older results are the second choice."""
        config = config_for(job, self.config)
        times = self._times.get(speed_key(config))
        if times:
            return sum(times) / len(times)
        return make_forecast(config, self.store).seconds_per_video

    def _remember_time(self, config: Config, seconds: float) -> None:
        times = self._times.setdefault(speed_key(config), [])
        times.append(seconds)
        del times[:-REMEMBERED_TIMES]

    def is_breaking_off(self) -> bool:
        return self._switch.is_pressed

    def current_state(self) -> str:
        if self.progress.state != RUNNING:
            return self.progress.state
        if self._stop_asked:
            return STOPPING
        return RUNNING if self._may_run.is_set() else PAUSED

    # ---- work ----

    def run(self) -> Progress:
        """Works until the queue is empty."""
        self._stop_asked = False
        self._stop_now_asked = False
        self.progress = Progress(state=RUNNING, waiting=len(self._queue))
        self._batch = Batch()
        try:
            while True:
                self._may_run.wait()
                job = self._next_job()
                if job is None:
                    break
                self._process(job)
            self._finish_batch()
        finally:
            self.progress.state = IDLE
            self.progress.video = ""
            self.progress.path = None
            self.progress.job = None
            self.progress.steps = Steps()
        return self.progress

    def prepare(self, job: Job, own_texts: dict[str, str] | None = None) -> Draft:
        """Everything except writing. The admin page uses it to try a prompt on one video."""
        config = config_for(job, self.config)

        steps = self.progress.steps
        steps.planned = plan_steps(config)
        steps.begin("Reading the video")
        info = read_info(job.video)
        episode = find_episode(job.video)
        site_info = read_site_info(job.video)

        with temporary_folder() as folder:
            steps.begin("Taking frames")
            frames = extract_frames(job.video, info, config.frames, folder)
            storyboard.save_frames(job.video, frames, config.frames)
            steps.note(Text("{number} frames", number=len(frames)))
            transcript = self._listen(job.video, frames, info, config, folder)

            found = None
            may_search = config.lookup.enabled and not config.network.isolated
            if may_search:
                steps.begin("Searching outside")
                found = look_up(search_words(job.video, episode), episode, config.lookup)
                steps.note(found.title if found else Text("Nothing was found"))

            sources = [found]

            def search(words: str) -> str:
                sources.append(look_up(words, None, config.lookup))
                return describe_found(sources[-1])

            outside_info = describe_found(found)
            facts = collect_facts(job.video, job.root, info, episode, site_info, transcript, outside_info, config)
            kind = kind_of(job.video, episode, config)
            describer = make_describer(config, own_texts, search if may_search else None, steps)
            description = describer.describe(frames, kind, facts)
            if sources[-1]:
                description.source = f"{sources[-1].source}: {sources[-1].title}"
            storyboard.add_notes(job.video, description)

        # A title that is already in the file name of an episode is better than an invented one.
        if episode and episode.title:
            description.title = episode.title
        elif episode and description.title.lower() == episode.show.lower():
            description.title = f"Episode {episode.number}"
        data = NfoData(
            description=description,
            recorded_on=recording_date(info, site_info),
            studio=str(site_info.get("uploader") or ""),
            collection=collection_name(job, config),
        )
        nfo_text = episode_nfo(data, episode) if episode else movie_nfo(data)
        return Draft(job.video, description, nfo_text, episode is not None, len(frames))

    def _next_job(self) -> Job | None:
        with self._lock:
            job = self._queue.popleft() if self._queue else None
            self.progress.waiting = len(self._queue)
            if job:
                self._switch = stopping.Switch()
                self.progress.steps = Steps()
                self.progress.video = job.video.name
                self.progress.path = job.video
                self.progress.job = job
                self.progress.started_at = time.monotonic()
        return job

    def _process(self, job: Job) -> None:
        started_at = time.monotonic()
        config = config_for(job, self.config)
        model = config.ollama.vision_model
        self.say(f"[{self._position()}] {job.video.name}")

        status = DONE
        message = ""
        frame_count = 0
        try:
            with stopping.listen_to(self._switch):
                draft = self.prepare(job)
            frame_count = draft.frame_count
            # From here on nothing can be stopped: half of the files would be worse than all or none.
            self.progress.steps.begin("Writing NFO and pictures")
            write_draft(job, draft, config)
            self._remember_changes(job)
        except stopping.Stopped:
            status = STOPPED
        except ModelRefused as refusal:
            status = REFUSED
            message = Text("The model refused: {reason}", reason=refusal)
        except (MediaError, OllamaError, BadAnswer, SpeechError, OSError) as error:
            status = FAILED
            message = message_of(error)

        seconds = time.monotonic() - started_at
        if status != STOPPED:
            self._count(status, message)
        if status == DONE:
            self._remember_time(config, seconds)
        # Series and covers may follow, but this video is not in work any more.
        self.progress.path = None
        self.progress.job = None
        self.progress.video = ""
        self._remember_steps(job.video)
        self.progress.steps = Steps()
        two_pass = config.frames.two_pass
        if status != STOPPED:
            self.store.save(Result(job.video, status, model, message, seconds, frame_count, two_pass))
        self.on_finished(job.video)
        self.say(f"  {status} in {seconds:.0f} s" + (f": {message}" if message else ""))

    def _remember_changes(self, job: Job) -> None:
        self._batch.videos.append(job.video)
        self._batch.roots.add(job.root)
        episode = find_episode(job.video)
        if episode and episode.show_folder:
            self._batch.shows[episode.show_folder] = job

    def _listen(self, video: Path, frames: list[Frame], info: MediaInfo, config: Config, folder: Path) -> str:
        if not config.speech.enabled or not info.has_audio:
            return ""
        self.progress.steps.begin("Listening to speech")
        if self._speech is None or self._speech.model_name != config.speech.model:
            self._speech = SpeechReader(config.speech.model)
        heard = self._speech.read(video, [frame.time for frame in frames], info.duration, folder)
        transcript = "\n".join(f"{clock(words.frame_time)}: {words.text}" for words in heard)
        self.progress.steps.write(transcript)
        if not heard:
            self.progress.steps.note(Text("Nothing was heard"))
        return transcript

    def _finish_batch(self) -> None:
        if not self._batch.videos:
            return
        changed = list(self._batch.videos)

        # Step 1. Series and seasons, from the finished episodes.
        for show_folder in sorted(self._batch.shows):
            if self._stop_now_asked:
                break
            self._open_switch()
            self._note(Text("Series: {name}", name=show_folder.name))
            config = config_for(self._batch.shows[show_folder], self.config)
            try:
                with stopping.listen_to(self._switch):
                    update_series(show_folder, make_describer(config), config.output.images)
                changed.append(show_folder)
            except stopping.Stopped:
                break
            except (OllamaError, BadAnswer, ModelRefused, OSError) as error:
                self._remember_error(message_of(error), show_folder.name)

        # Step 2. Covers of folders.
        if self.config.output.images and self.config.output.folder_covers and not self._stop_now_asked:
            self._note(Text("Folder covers"))
            for root in sorted(self._batch.roots):
                changed += [cover.parent for cover in write_folder_covers(root)]

        # Step 3. Jellyfin reads the new files.
        self.progress.server_notes = []
        for server in self.config.jellyfin:
            if server.rescan_after and not self._stop_now_asked:
                self._update_server(server, changed)

    def _update_server(self, server: JellyfinServer, changed: list[Path]) -> None:
        """One server that is switched off must not keep the others from the new data."""
        self._open_switch()
        self._note(Text("Jellyfin is scanning the libraries"))
        try:
            with stopping.listen_to(self._switch):
                text = update_jellyfin(server, changed)
        except stopping.Stopped:
            self._note("")
            return
        except JellyfinError as error:
            self._remember_error(message_of(error), server.title)
            return
        self._note(text)
        self.progress.server_notes = [*self.progress.server_notes, ServerNote(server.title, text)]

    def _open_switch(self) -> None:
        """A new switch for the next long step. A stop asked a moment ago counts for it too."""
        with self._lock:
            self._switch = stopping.Switch()
            if self._stop_now_asked:
                self._switch.press()

    def _count(self, status: str, message: str) -> None:
        if status == DONE:
            self.progress.done += 1
        elif status == REFUSED:
            self.progress.refused += 1
        else:
            self.progress.failed += 1
        if message:
            self.progress.last_error = message
            self.progress.last_error_about = self.progress.video

    def _remember_error(self, message: str, about: str) -> None:
        self.progress.last_error = message
        self.progress.last_error_about = about
        self.say(f"! {about}: {message}")

    def _note(self, text: str) -> None:
        self.progress.note = text
        self.say(text)

    def _position(self) -> str:
        finished = self.progress.done + self.progress.refused + self.progress.failed
        return f"{finished + 1}/{finished + 1 + self.progress.waiting}"


def speed_key(config: Config) -> tuple:
    """Videos with the same values here take about the same time."""
    frames = config.frames
    speech_model = config.speech.model if config.speech.enabled else ""
    return config.ollama.vision_model, frames.count, frames.width, frames.two_pass, speech_model


def make_describer(
    config: Config,
    own_texts: dict[str, str] | None = None,
    search: Callable[[str], str] | None = None,
    steps: Steps | None = None,
) -> Describer:
    return Describer(Ollama(config.ollama.url, config.ollama.timeout_seconds), config, own_texts, search, steps)


def write_draft(job: Job, draft: Draft, config: Config) -> None:
    state = read_state(nfo_path(job.video))
    if state.owner == FOREIGN and not job.overwrite_foreign:
        raise OSError(Text("This NFO was made by another program, it was left as it is"))
    if state.is_edited and not job.overwrite_foreign:
        raise OSError(Text("This text was edited by hand, it was left as it is"))
    write_file(nfo_path(job.video), draft.nfo_text)
    if config.output.images:
        write_video_pictures(job.video, draft.description.best_times, draft.is_episode)


def collection_name(job: Job, config: Config) -> str:
    """Videos of one subfolder become one collection. Videos right in the library folder get none."""
    if config.output.collection != "folder" or job.video.parent == job.root:
        return ""
    return clean_name(job.video.parent.name)


def update_jellyfin(server: JellyfinServer, changed: list[Path]) -> str:
    """The server finds new files itself, then reads the changed ones again. Files it does not have are skipped."""
    jellyfin = Jellyfin(server.url, server.api_key)
    has_finished = jellyfin.scan_libraries()
    refreshed = jellyfin.refresh(list(dict.fromkeys(changed)))
    covers = jellyfin.update_collection_covers()
    if not has_finished:
        return Text("Jellyfin is still scanning, new data will appear a little later")
    return Text("Jellyfin has read the new data: {items} items, {covers} covers", items=refreshed, covers=covers)


def plan_steps(config: Config) -> list[str]:
    names = ["Reading the video", "Taking frames"]
    if config.speech.enabled:
        names.append("Listening to speech")
    if config.lookup.enabled and not config.network.isolated:
        names.append("Searching outside")
    if config.frames.two_pass:
        names += [FIRST_PASS, SECOND_PASS]
    else:
        names.append(LOOKING)
    names.append("Writing NFO and pictures")
    return names
