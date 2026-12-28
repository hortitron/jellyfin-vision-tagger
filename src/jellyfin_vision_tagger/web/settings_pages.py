"""Settings pages: Jellyfin, models, frames, prompts."""

from pathlib import Path

from fastapi import FastAPI, Form, HTTPException, Request

from .. import prompts_store, recommended, speech
from ..config import (
    PRESETS,
    Config,
    apply_preset,
    load_config,
    load_saved_config,
    matching_preset,
)
from ..describe import ModelRefused
from ..forecast import make_forecast, readable_time
from ..library import find_videos, is_video
from ..media import place_frames
from ..network import check_internet
from ..ollama import Model, Ollama, OllamaError
from ..runner import Draft, Job, Runner, library_of, write_draft
from ..text import Text, message_of
from .background import Task
from .site import Site, allowed_path, mask

SPEECH_MODELS = ("tiny", "base", "small", "medium", "large-v3")
MOST_FILES_SHOWN = 300


def add_settings_pages(app: FastAPI, site: Site) -> None:
    # ---- the internet ----

    @app.post("/isolation", status_code=204)
    def isolate(isolated: bool = Form(False)):
        config = load_saved_config()
        config.network.isolated = isolated
        site.save(config)

    # ---- models ----

    @app.get("/models")
    def models_page(request: Request, message: str = ""):
        config = load_config()
        models = []
        error = ""
        try:
            models = Ollama(config.ollama.url).models()
        except OllamaError as problem:
            error = message_of(problem)
        return site.page(
            request,
            "models.html",
            section="models",
            settings=config.ollama,
            two_pass=config.frames.two_pass,
            models=models,
            names=[model.name for model in models],
            usual=recommended.USUAL,
            uncensored=recommended.UNCENSORED,
            other_models=models_outside_lists(models),
            error=error,
            message=message,
        )

    @app.post("/models/save")
    def save_models(
        request: Request,
        url: str = Form(""),
        vision_model: str = Form(""),
        writer_model: str = Form(""),
        big_model: str = Form(""),
    ):
        config = load_saved_config()
        config.ollama.url = url.strip() or config.ollama.url
        config.ollama.vision_model = vision_model or config.ollama.vision_model
        config.ollama.writer_model = writer_model
        config.ollama.big_model = big_model
        site.save(config)
        message = Text("Saved")
        try:
            if not Ollama(config.ollama.url).can_see(config.ollama.vision_model):
                message = Text("Saved, but {model} cannot look at pictures", model=config.ollama.vision_model)
        except OllamaError:
            message = Text("Saved, but Ollama does not answer")
        return models_page(request, message)

    @app.post("/models/download")
    def download_model(request: Request, name: str = Form(...)):
        ollama = Ollama(load_config().ollama.url)

        def work(task: Task) -> str:
            for text, percent in ollama.pull(name.strip()):
                # The user may have isolated the program in the middle of a download.
                check_internet()
                task.text = text
                task.percent = percent
            return name.strip()

        site.model_download.start(work)
        return download_progress(request)

    @app.get("/models/download")
    def download_progress(request: Request):
        return site.part(request, "download.html", task=site.model_download)

    @app.post("/models/delete")
    def delete_model(request: Request, name: str = Form(...)):
        if is_working():
            return models_page(request, Text("There are jobs in the queue. Delete the model when they are done."))
        try:
            Ollama(load_config().ollama.url).delete(name)
        except OllamaError as error:
            return models_page(request, message_of(error))
        site.health.check_soon()
        return models_page(request, Text("{model} is deleted", model=name))

    def is_working() -> bool:
        """A job or a prompt test may need any of the models."""
        runner = site.worker.runner
        return bool(runner.progress.path or runner.waiting_jobs() or site.prompt_test.is_running)

    # ---- frames ----

    @app.get("/frames")
    def frames_page(request: Request, message: str = ""):
        config = load_config()
        return site.page(
            request,
            "frames.html",
            section="frames",
            config=config,
            presets=PRESETS,
            active_preset=matching_preset(config),
            speech_models=SPEECH_MODELS,
            speech_is_installed=speech.is_installed(),
            speech_command=speech.install_command(),
            masked_tmdb_key=mask(config.lookup.tmdb_key),
            message=message,
            **forecast_values(config),
        )

    @app.post("/frames/preset/{name}")
    def choose_preset(request: Request, name: str):
        if name not in PRESETS:
            raise HTTPException(404)
        config = load_saved_config()
        apply_preset(config, name)
        site.save(config)
        return frames_page(request, Text("Saved"))

    @app.post("/frames/forecast")
    async def frames_forecast(request: Request):
        config = load_config()
        fill_frames(config, await request.form())
        return site.part(request, "forecast.html", config=config, **forecast_values(config))

    @app.post("/frames/save")
    async def save_frames(request: Request):
        form = await request.form()
        config = load_saved_config()
        fill_frames(config, form)
        config.speech.enabled = "speech" in form
        if form.get("speech_model") in SPEECH_MODELS:
            config.speech.model = form["speech_model"]
        config.lookup.enabled = "search" in form
        config.lookup.wikipedia = str(form.get("wikipedia", "")).strip().lower() or "en"
        if str(form.get("tmdb_key", "")).strip():
            config.lookup.tmdb_key = str(form["tmdb_key"]).strip()
        if "forget_tmdb_key" in form:
            config.lookup.tmdb_key = ""
        site.save(config)
        return frames_page(request, Text("Saved"))

    def forecast_values(config: Config) -> dict:
        frames = config.frames
        forecast = make_forecast(config, site.store)
        start = frames.skip_start_percent
        end = 100 - frames.skip_end_percent
        seconds = forecast.seconds_per_video
        return {
            "ratio": forecast.compared_to_normal,
            "per_video": readable_time(seconds) if seconds else "",
            "marks": place_frames(start, end, frames.count, frames.dense_start, []),
        }

    # ---- prompts ----

    @app.get("/prompts")
    def prompts_page(request: Request, template: str = "one_pass", set_name: str = "", message: str = ""):
        config = load_config()
        sets = prompts_store.list_sets()
        set_name = set_name or config.output.prompt_set
        if set_name not in sets:
            set_name = prompts_store.STANDARD_SET
        if template not in prompts_store.TEMPLATES:
            template = "one_pass"
        return site.page(
            request,
            "prompts.html",
            section="prompts",
            template=template,
            templates=prompts_store.TEMPLATES,
            sets=sets,
            set_name=set_name,
            standard=prompts_store.STANDARD_SET,
            active_set=config.output.prompt_set,
            text=prompts_store.read_template(set_name, template),
            placeholders=prompts_store.placeholders_of(template),
            language=config.output.language,
            test_videos=videos_for_test(config),
            message=message,
        )

    @app.post("/prompts/save")
    def save_prompt(
        request: Request,
        template: str = Form(...),
        set_name: str = Form(...),
        new_set: str = Form(""),
        text: str = Form(...),
    ):
        target = new_set.strip() or set_name
        try:
            prompts_store.save_template(target, template, text)
        except prompts_store.PromptError as error:
            return prompts_page(request, template, set_name, message_of(error))
        return prompts_page(request, template, target, Text("Saved"))

    @app.post("/prompts/reset")
    def reset_prompt(request: Request, template: str = Form(...), set_name: str = Form(...)):
        prompts_store.reset_template(set_name, template)
        return prompts_page(request, template, set_name, Text("The standard text is back"))

    @app.post("/prompts/settings")
    def save_prompt_settings(
        request: Request, active_set: str = Form(""), language: str = Form(""), own_language: str = Form("")
    ):
        config = load_saved_config()
        if active_set in prompts_store.list_sets():
            config.output.prompt_set = active_set
        config.output.language = own_language.strip() or language.strip() or config.output.language
        site.save(config)
        return prompts_page(request, message=Text("Saved"))

    @app.post("/prompts/delete")
    def delete_prompt_set(request: Request, set_name: str = Form(...)):
        config = load_saved_config()
        try:
            prompts_store.delete_set(set_name)
        except prompts_store.PromptError as error:
            return prompts_page(request, message=message_of(error))
        if config.output.prompt_set == set_name:
            config.output.prompt_set = prompts_store.STANDARD_SET
            site.save(config)
        return prompts_page(request, set_name=prompts_store.STANDARD_SET, message=Text("The set is deleted"))

    @app.post("/prompts/try")
    def try_prompt(
        request: Request,
        template: str = Form(...),
        set_name: str = Form(...),
        text: str = Form(...),
        video: str = Form(""),
    ):
        """Runs one video with the text from the editor. Nothing is written until the user says so."""
        if not video.strip():
            return site.notice(request, Text("Choose a video first"), is_error=True)
        path = allowed_path(video)
        if not is_video(path):
            return site.notice(request, Text("Choose a video first"), is_error=True)
        config = load_config()
        config.output.prompt_set = set_name
        job = Job(video=path, root=Path(library_of(path, config).path))
        runner = Runner(config, site.store, say=lambda message: None)

        def work(task: Task) -> tuple[Job, Draft]:
            try:
                return job, runner.prepare(job, own_texts={template: text})
            except ModelRefused as refusal:
                raise RuntimeError(Text("The model refused: {reason}", reason=refusal)) from refusal

        site.prompt_test.start(work)
        return prompt_result(request)

    @app.get("/prompts/try")
    def prompt_result(request: Request):
        return site.part(request, "try_result.html", task=site.prompt_test)

    @app.post("/prompts/write")
    def write_result(request: Request):
        if site.prompt_test.result is None:
            return site.notice(request, Text("There is no result to write"), is_error=True)
        job, draft = site.prompt_test.result
        try:
            write_draft(job, draft, load_config())
        except OSError as error:
            return site.notice(request, message_of(error), is_error=True)
        site.store.forget(job.video)
        site.index.update(job.video)
        return site.notice(request, Text("Written next to the video"))


def models_outside_lists(models: list[Model]) -> list[Model]:
    """Downloaded models that are in none of the two lists on the page."""
    listed = {offer.name.lower() for offer in recommended.USUAL + recommended.UNCENSORED}
    return [model for model in models if model.name.lower() not in listed]


def videos_for_test(config: Config) -> list[Path]:
    videos = []
    for library in config.libraries:
        videos += find_videos(Path(library.path))
    return videos[:MOST_FILES_SHOWN]


def fill_frames(config: Config, form) -> None:
    """Numbers from the form, kept inside sensible limits."""
    frames = config.frames
    frames.count = read_number(form, "count", frames.count, 1, 60)
    frames.width = read_number(form, "width", frames.width, 160, 1920)
    frames.skip_start_percent = read_number(form, "skip_start_percent", frames.skip_start_percent, 0, 45)
    frames.skip_end_percent = read_number(form, "skip_end_percent", frames.skip_end_percent, 0, 45)
    config.ollama.context = read_number(form, "context", config.ollama.context, 2048, 262144)
    frames.method = "scenes" if form.get("method") == "scenes" else "uniform"
    frames.two_pass = "two_pass" in form
    frames.dense_start = "dense_start" in form


def read_number(form, name: str, current: int, smallest: int, biggest: int) -> int:
    try:
        number = int(form.get(name, current))
    except ValueError:
        return current
    return max(smallest, min(biggest, number))
