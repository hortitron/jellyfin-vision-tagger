"""Jellyfin on the admin page: one or more servers, their libraries and what comes first there."""

import functools
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Form, HTTPException, Request

from .. import priority
from ..config import (
    DEFAULT_JELLYFIN,
    FROM_ENVIRONMENT,
    JellyfinServer,
    load_config,
    load_saved_config,
    new_server_id,
)
from ..jellyfin import Jellyfin, JellyfinError
from ..text import Text, message_of
from .security import is_local
from .site import Site, mask

# macOS, then Linux
PLACES_OF_DISKS = ("/Volumes", "/mnt", "/media")


def add_jellyfin_pages(app: FastAPI, site: Site) -> None:
    @app.get("/jellyfin")
    def jellyfin_page(request: Request, message: str = "", error: str = ""):
        return site.page(
            request,
            "jellyfin.html",
            section="jellyfin",
            servers=load_config().jellyfin,
            default_url=DEFAULT_JELLYFIN,
            from_environment=FROM_ENVIRONMENT,
            mask=mask,
            message=message,
            error=error,
        )

    @app.get("/jellyfin/{server_id}/libraries")
    def libraries_of_server(request: Request, server_id: str):
        """Loaded after the page, so that a server that is switched off does not hold it up."""
        server = find_server(server_id)
        try:
            libraries = Jellyfin(server.url, server.api_key).libraries()
        except JellyfinError as error:
            return site.notice(request, message_of(error), is_error=True)
        return site.part(
            request,
            "jellyfin_libraries.html",
            server=server,
            libraries=libraries,
            connected=[library.path for library in load_config().libraries],
            local_folder=functools.partial(local_folder, server_is_here=is_local(urlsplit(server.url).hostname or "")),
            has_backup=priority.has_backup,
        )

    @app.post("/jellyfin/check")
    def check_server(request: Request, server_id: str = Form(""), url: str = Form(""), api_key: str = Form("")):
        try:
            key = key_for(server_id, url, api_key)
            answer = Jellyfin(clean_address(url), key).check()
        except JellyfinError as error:
            return site.notice(request, message_of(error), is_error=True)
        return site.notice(request, Text("Connected: {server}", server=answer))

    @app.post("/jellyfin/save")
    def save_server(
        request: Request,
        server_id: str = Form(""),
        name: str = Form(""),
        url: str = Form(""),
        api_key: str = Form(""),
        rescan_after: bool = Form(False),
    ):
        try:
            key = key_for(server_id, url, api_key)
            check_new_address(server_id, url)
        except JellyfinError as error:
            return jellyfin_page(request, error=message_of(error))
        config = load_saved_config()
        server = JellyfinServer(
            id=server_id or new_server_id(),
            name=name.strip(),
            url=clean_address(url),
            api_key=key,
            rescan_after=rescan_after,
        )
        if server_id:
            config.jellyfin = [server if saved.id == server_id else saved for saved in config.jellyfin]
        else:
            config.jellyfin.append(server)
        site.save(config)
        return jellyfin_page(request, message=Text("Saved"))

    @app.post("/jellyfin/remove")
    def remove_server(request: Request, server_id: str = Form(...)):
        config = load_saved_config()
        config.jellyfin = [server for server in config.jellyfin if server.id != server_id]
        site.save(config)
        return jellyfin_page(request, message=Text("The server is no longer in the list"))

    @app.post("/jellyfin/priority/{action}")
    def library_priority(
        request: Request,
        action: str,
        server_id: str = Form(...),
        library_id: str = Form(...),
        offline: bool = Form(False),
    ):
        """plan shows what would change, apply changes it, restore puts the old settings back."""
        server = find_server(server_id)
        jellyfin = Jellyfin(server.url, server.api_key)
        try:
            if action == "restore":
                priority.restore(jellyfin, server.id, library_id)
                return site.notice(request, Text("The old settings of the library are back"))
            plan = priority.plan_priority(jellyfin, library_id, offline)
            if action == "plan":
                return site.part(request, "priority_plan.html", server=server, plan=plan, offline=offline)
            if action == "apply":
                page_has_undo = priority.has_backup(server.id, library_id)
                priority.apply_priority(jellyfin, server.id, plan)
                return site.part(
                    request,
                    "priority_done.html",
                    text=Text("Done: your data comes first in {name}", name=plan.library_name),
                    server=server,
                    library_id=library_id,
                    page_has_undo=page_has_undo,
                )
        except JellyfinError as error:
            return site.notice(request, message_of(error), is_error=True)
        raise HTTPException(404)


def find_server(server_id: str) -> JellyfinServer:
    for server in load_config().jellyfin:
        if server.id == server_id:
            return server
    raise HTTPException(404, "There is no such server")


def key_for(server_id: str, url: str, typed_key: str) -> str:
    """The field is empty when the key was not changed: the page never gets the whole key back.

    A saved key must not travel to another server.
    """
    if server_id == FROM_ENVIRONMENT:
        raise JellyfinError(Text("This server comes from JELLYFIN_URL and JELLYFIN_API_KEY"))
    if typed_key.strip():
        return typed_key.strip()
    if not server_id:
        raise JellyfinError(Text("The API key is empty"))
    server = find_server(server_id)
    if not same_server(url, server.url):
        raise JellyfinError(Text("This is another address, so enter its API key"))
    return server.api_key


def check_new_address(server_id: str, url: str) -> None:
    for server in load_config().jellyfin:
        if server.id != server_id and same_server(url, server.url):
            raise JellyfinError(Text("This server is already in the list"))


def local_folder(server_folder: str, server_is_here: bool = False) -> str:
    """The same folder as this computer sees it, or an empty string.

    Jellyfin in Docker says /media/video, here it is /Volumes/Films/video. The end of the path is the same,
    so it is looked for on every mounted disk, the longest end first. A server on this very computer
    may also show the home folder.
    """
    if Path(server_folder).is_dir():
        return server_folder
    names = [name for name in server_folder.replace("\\", "/").split("/") if name]
    places = mounted_disks()
    if server_is_here:
        places.append(Path.home())
    for start in range(len(names)):
        found = [place.joinpath(*names[start:]) for place in places]
        found = [folder for folder in found if folder.is_dir()]
        if len(found) == 1:
            return str(found[0])
        if found:
            return ""
    return ""


def mounted_disks() -> list[Path]:
    disks = []
    for place in PLACES_OF_DISKS:
        try:
            disks += [disk for disk in Path(place).iterdir() if disk.is_dir()]
        except OSError:
            continue
    return disks


def clean_address(url: str) -> str:
    """An address copied from the browser ends with /web/#/home, the API needs only the part before it."""
    without_page = url.strip().split("#")[0].rstrip("/")
    return without_page.removesuffix("/index.html").removesuffix("/web").rstrip("/")


def same_server(first: str, second: str) -> bool:
    return server_of(first) == server_of(second)


def server_of(url: str) -> tuple[str, str]:
    parts = urlsplit(url.strip())
    return parts.scheme.lower(), parts.netloc.lower()
