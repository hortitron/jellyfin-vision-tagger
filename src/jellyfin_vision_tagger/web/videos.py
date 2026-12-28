"""Pages about videos: one video with its frames, a folder, the libraries, the queue."""

import hashlib
from pathlib import Path
from urllib.parse import urlencode

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response

from .. import storyboard
from ..config import Library, load_config, load_saved_config
from ..describe import Description, clean_list
from ..jellyfin import Jellyfin, JellyfinError
from ..library import KINDS, is_video
from ..nfo import FOREIGN, MISSING, OURS, edit_nfo, nfo_path, read_description, read_state
from ..runner import Job, WorkRules, library_of, needs_work
from ..text import Text, message_of
from .index import read_entry
from .site import Site, allowed_path

MOST_SHOWN = 300
# Stands in status.html, the fingerprint of the rest is put into it
EMPTY_FINGERPRINT = 'name="drawn" value=""'


def add_video_pages(app: FastAPI, site: Site) -> None:
    @app.get("/")
    def start_page():
        """Opens what matters now: the video in work, else the next new one."""
        now = site.worker.runner.progress.path
        entry = site.index.first_new()
        if now or entry:
            video = now or entry.video
            return RedirectResponse(address_of("/video", video), status_code=303)
        return RedirectResponse("/libraries", status_code=303)

    # ---- one video ----

    @app.get("/video")
    def video_page(request: Request, path: str, message: str = ""):
        video = allowed_video(path)
        entry = read_entry(video)
        waiting = {job.video for job in site.worker.runner.waiting_jobs()}
        problem = next((result for result in site.store.problems() if result.path == video), None)
        config = load_config()
        return site.page(
            request,
            "video.html",
            selected=video,
            entry=entry,
            video_state=site.state_of(entry, waiting, {video: problem.status} if problem else {}),
            problem=problem,
            nfo=read_state(nfo_path(video)),
            text=read_description(nfo_path(video)),
            board=storyboard.read(video),
            models=site.model_names(),
            search_is_on=config.lookup.enabled,
            steps=site.worker.runner.steps_of(video),
            steps_ahead=site.worker.runner.steps_ahead(video),
            message=message,
        )

    @app.get("/video/frames")
    def video_frames(request: Request, path: str):
        """Frames of a video that was not described yet: what the model is going to see."""
        video = allowed_video(path)
        try:
            board = storyboard.make_preview(video, load_config().frames)
        except Exception as error:
            return site.notice(request, message_of(error), is_error=True)
        return site.part(request, "strip.html", board=board, video=video, video_state="new")

    @app.get("/video/frame")
    def video_frame(path: str, index: int):
        picture = storyboard.picture_of(allowed_video(path), index)
        if picture is None or not picture.exists():
            raise HTTPException(404)
        return FileResponse(picture, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})

    @app.post("/video/describe")
    def describe_video(request: Request, path: str = Form(...), model: str = Form(""), search: bool = Form(False)):
        """The user asks for this very video, so an edited text may be replaced. An NFO of others never is."""
        video = allowed_video(path)
        state = read_state(nfo_path(video))
        if state.owner == FOREIGN:
            return video_page(request, path, Text("This NFO was made by another program, it is not changed here"))
        root = Path(library_of(video, load_config()).path)
        job = Job(video=video, root=root, model=model, overwrite_foreign=state.is_edited, search=search)
        site.worker.add([job])
        site.store.forget(video)
        return video_page(request, path)

    @app.post("/video/text")
    def save_text(
        request: Request,
        path: str = Form(...),
        title: str = Form(""),
        tagline: str = Form(""),
        plot: str = Form(""),
        genres: str = Form(""),
        tags: str = Form(""),
    ):
        video = allowed_video(path)
        description = Description(
            title=title.strip(),
            tagline=tagline.strip(),
            plot=plot.replace("\r\n", "\n").strip(),
            genres=clean_list(genres.split(",")),
            tags=clean_list(tags.split(",")),
        )
        try:
            edit_nfo(nfo_path(video), description)
        except OSError as error:
            return video_page(request, path, message_of(error))
        site.index.update(video)
        return video_page(request, path, tell_jellyfin(video))

    # ---- a folder ----

    @app.get("/folder")
    def folder_page(request: Request, path: str, message: str = ""):
        folder = allowed_path(path)
        config = load_config()
        library = library_of(folder, config)
        entries = site.index.entries_under(folder)
        return site.page(
            request,
            "folder.html",
            selected=folder,
            folder=folder,
            library=library if str(folder) == library.path else None,
            kinds=KINDS,
            entries=entries[:MOST_SHOWN],
            hidden_count=max(0, len(entries) - MOST_SHOWN),
            found=len(entries),
            new_count=sum(1 for entry in entries if entry.owner == MISSING),
            ours_count=sum(1 for entry in entries if entry.owner == OURS and not entry.is_edited),
            has_frames=lambda video: storyboard.read(video) is not None,
            search_is_on=config.lookup.enabled,
            message=message,
        )

    @app.post("/folder/describe")
    def describe_folder(request: Request, path: str = Form(...), redo: bool = Form(False), search: bool = Form(False)):
        folder = allowed_path(path)
        config = load_config()
        root = Path(library_of(folder, config).path)
        site.index.read_all()
        jobs = []
        for entry in site.index.entries_under(folder):
            if needs_work(entry.video, WorkRules(redo=redo), config.ollama.vision_model):
                jobs.append(Job(video=entry.video, root=root, search=search))
        added = site.worker.add(jobs)
        if not added:
            return folder_page(request, path, Text("There is nothing to describe here"))
        return folder_page(request, path, Text("Added to the queue: {number}", number=added))

    # ---- libraries ----

    @app.get("/libraries")
    def libraries_page(request: Request, message: str = ""):
        return site.page(
            request,
            "libraries.html",
            section="libraries",
            libraries=load_config().libraries,
            offered_folder=offered_folder(),
            kinds=KINDS,
            unfinished=site.store.problems(),
            message=message,
        )

    @app.post("/libraries/add")
    def add_library(request: Request, path: str = Form(...), name: str = Form(""), kind: str = Form("auto")):
        folder = Path(path.strip()).expanduser()
        if not folder.is_dir():
            return libraries_page(request, Text("There is no folder {path} on this computer", path=folder))
        folder = folder.resolve()
        config = load_saved_config()
        if any(library.path == str(folder) for library in config.libraries):
            return libraries_page(request, Text("This folder is already connected"))
        kind = kind if kind in KINDS else "auto"
        config.libraries.append(Library(path=str(folder), name=name.strip() or folder.name, kind=kind))
        site.save(config)
        site.index.read_all()
        return folder_page(request, str(folder), Text("The library is connected"))

    @app.post("/libraries/kind")
    def change_kind(request: Request, path: str = Form(...), kind: str = Form(...)):
        config = load_saved_config()
        for library in config.libraries:
            if library.path == path and kind in KINDS:
                library.kind = kind
        site.save(config)
        return folder_page(request, path, Text("Saved"))

    @app.post("/libraries/remove")
    def remove_library(request: Request, path: str = Form(...)):
        config = load_saved_config()
        removed = [library for library in config.libraries if library.path == path]
        config.libraries = [library for library in config.libraries if library.path != path]
        site.save(config)
        for library in removed:
            for entry in site.index.entries_under(Path(library.path)):
                storyboard.delete(entry.video)
        site.index.read_all()
        return libraries_page(request, Text("The library is removed from the list, its files were not touched"))

    @app.post("/libraries/forget")
    def forget(request: Request, path: str = Form(...)):
        site.store.forget(Path(path))
        return libraries_page(request)

    # ---- the list and the queue ----

    @app.get("/list")
    def video_list(request: Request, selected: str = ""):
        return site.part(request, "list.html", **site.list_values(Path(selected) if selected else None))

    @app.get("/status")
    def status(request: Request, seen: str = "", drawn: str = ""):
        values = site.status_values()
        content = site.part(request, "status.html", **values).body.decode()
        fingerprint = hashlib.sha256(content.encode()).hexdigest()[:16]
        if drawn == fingerprint:
            # Nothing new: the page keeps its links and buttons, so a click is never lost in between.
            return Response(status_code=204)
        answer = HTMLResponse(content.replace(EMPTY_FINGERPRINT, f'name="drawn" value="{fingerprint}"'))
        if seen and seen != values["token"]:
            answer.headers["HX-Trigger"] = "work-changed"
        return answer

    @app.post("/queue/{action}")
    def queue_button(request: Request, action: str):
        runner = site.worker.runner
        actions = {
            "pause": runner.pause,
            "resume": runner.resume,
            "stop": runner.stop_after_current,
            "stop-now": runner.stop_now,
            "clear": site.clear_finished,
        }
        if action not in actions:
            raise HTTPException(404)
        actions[action]()
        return status_after_change(request)

    @app.post("/jobs/remove")
    def remove_job(request: Request, path: str = Form(...), state: str = Form(...)):
        """Takes a job off the page. A description that is already written stays next to the video."""
        video = Path(path)
        if state == "now":
            site.worker.runner.remove_current(video)
        elif state == "waiting":
            site.worker.runner.remove_waiting(video)
        else:
            site.store.forget(video)
            site.worker.runner.forget_error(video.name)
        return status_after_change(request)

    def status_after_change(request: Request) -> Response:
        answer = status(request)
        answer.headers["HX-Trigger"] = "work-changed"
        return answer

    @app.get("/video/answer")
    def model_answer(request: Request, path: str):
        """What the model has written so far about the video in work."""
        progress = site.worker.runner.progress
        step = progress.steps.current if progress.path == Path(path) else None
        return site.part(request, "answer.html", step=step)

    def tell_jellyfin(video: Path) -> str:
        servers = load_config().jellyfin
        if not servers:
            return Text("Saved")
        all_answered = True
        for server in servers:
            try:
                Jellyfin(server.url, server.api_key).refresh([video])
            except JellyfinError:
                all_answered = False
        if not all_answered:
            return Text("Saved. Jellyfin does not answer and will read the text later.")
        return Text("Saved, Jellyfin is reading the new text")


def offered_folder() -> str:
    """The usual folder with videos on this computer that is not connected yet, or an empty string."""
    connected = [library.path for library in load_config().libraries]
    for folder in (Path.home() / "Movies", Path.home() / "Videos", Path("/media")):
        if folder.is_dir() and str(folder.resolve()) not in connected:
            return str(folder)
    return ""


def allowed_video(path: str) -> Path:
    video = allowed_path(path)
    if not is_video(video):
        raise HTTPException(404, "This is not a video")
    return video


def address_of(page: str, path: Path) -> str:
    return f"{page}?{urlencode({'path': str(path)})}"
