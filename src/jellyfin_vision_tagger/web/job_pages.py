"""The form behind the plus sign: which videos to describe, and with what."""

from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, Form, HTTPException, Request

from .. import prompts_store, speech
from ..config import PRESETS, load_config
from ..nfo import MISSING, OURS
from ..runner import Job, JobSettings, WorkRules, needs_work
from ..text import Text
from .index import Group
from .settings_pages import SPEECH_MODELS
from .site import Site


def add_job_pages(app: FastAPI, site: Site) -> None:
    @app.get("/jobs/new")
    def new_job_page(request: Request, library: str = "", message: str = ""):
        config = load_config()
        paths = [known.path for known in config.libraries]
        if library not in paths:
            library = paths[0] if paths else ""
        # Folders added a moment ago appear the next time the form is opened.
        site.index.read_soon()
        return site.page(
            request,
            "new_job.html",
            libraries=config.libraries,
            library_path=library,
            folders=folders_of(library),
            count_new=count_new,
            count_ours=count_ours,
            models=site.model_names(),
            presets=PRESETS,
            prompt_sets=prompts_store.list_sets(),
            speech_models=SPEECH_MODELS,
            speech_is_installed=speech.is_installed(),
            speech_command=speech.install_command(),
            config=config,
            message=message,
        )

    @app.get("/jobs/folders")
    def folder_choice(request: Request, library: str):
        return site.part(
            request, "job_folders.html", folders=folders_of(library), count_new=count_new, count_ours=count_ours
        )

    @app.post("/jobs/add")
    def add_job(
        request: Request,
        library: str = Form(...),
        scope: str = Form("all"),
        folders: Annotated[list[str] | None, Form()] = None,
        redo: bool = Form(False),
        model: str = Form(""),
        preset: str = Form(""),
        prompt_set: str = Form(""),
        language: str = Form(""),
        own_language: str = Form(""),
        speech_wanted: bool = Form(False),
        speech_model: str = Form(""),
        search: bool = Form(False),
    ):
        # Step 1. Check what came from the form.
        config = load_config()
        if library not in [known.path for known in config.libraries]:
            raise HTTPException(404, "This library is not connected")
        settings = JobSettings(
            preset=preset if preset in PRESETS else "",
            prompt_set=prompt_set if prompt_set in prompts_store.list_sets() else "",
            language=own_language.strip() or language.strip(),
            speech=speech_wanted,
            speech_model=speech_model if speech_model in SPEECH_MODELS else "",
        )

        if scope == "folders" and not folders:
            return new_job_page(request, library, Text("Choose at least one folder"))

        # Step 2. Find the videos: in the chosen folders, or in the whole library.
        site.index.read_all()
        rules = WorkRules(redo=redo)
        jobs = []
        for group in folders_of(library):
            if scope == "folders" and str(group.folder) not in folders:
                continue
            for entry in group.entries:
                if needs_work(entry.video, rules, model or config.ollama.vision_model):
                    jobs.append(Job(entry.video, Path(library), model=model, search=search, settings=settings))

        # Step 3. Put them into the queue.
        added = site.worker.add(jobs)
        if not added:
            return new_job_page(request, library, Text("There is nothing to describe here"))
        return new_job_page(request, library, Text("Added to the queue: {number}", number=added))

    def folders_of(library: str) -> list[Group]:
        return [group for group in site.index.groups() if str(group.library) == library]


def count_new(group: Group) -> int:
    return sum(1 for entry in group.entries if entry.owner == MISSING)


def count_ours(group: Group) -> int:
    """Videos that would be described again."""
    return sum(1 for entry in group.entries if entry.owner == OURS and not entry.is_edited)
