"""Admin page. Every action goes through the same Runner and config file as the command line."""

import asyncio
from urllib.parse import urlsplit

import uvicorn
from fastapi import FastAPI, Form, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from ..config import load_config, password_matches
from ..text import Text
from .i18n import COOKIE as LANGUAGE_COOKIE
from .i18n import LANGUAGES
from .jellyfin_pages import add_jellyfin_pages
from .job_pages import add_job_pages
from .security import COOKIE, check_request, is_local, new_session
from .settings_pages import add_settings_pages
from .site import FOLDER, Site
from .videos import add_video_pages

WRONG_PASSWORD_DELAY = 1
ONE_YEAR = 365 * 24 * 3600
PAGE_RULES = "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'"


class PasswordNeeded(Exception):
    """The page would be open to the network without a password."""


def run_server(host: str, port: int) -> None:
    if not is_local(host) and not load_config().web.password_hash:
        raise PasswordNeeded(
            "Other computers could open the page, so a password is required. Set the variable JVT_PASSWORD."
        )
    print(f"Admin page: http://{host}:{port}")
    uvicorn.run(create_app(), host=host, port=port, log_level="warning")


def create_app() -> FastAPI:
    app = FastAPI(title="jellyfin-vision-tagger", docs_url=None, redoc_url=None, openapi_url=None)
    app.mount("/static", StaticFiles(directory=FOLDER / "static"), name="static")
    site = Site()

    @app.middleware("http")
    async def guard(request: Request, call_next):
        answer = check_request(request) or await call_next(request)
        # The browser is not allowed to load anything from other sites either.
        answer.headers["Content-Security-Policy"] = PAGE_RULES
        return answer

    add_entrance(app, site)
    add_video_pages(app, site)
    add_job_pages(app, site)
    add_jellyfin_pages(app, site)
    add_settings_pages(app, site)
    return app


def add_entrance(app: FastAPI, site: Site) -> None:
    @app.get("/login")
    def login_page(request: Request):
        return site.part(request, "login.html", error="")

    @app.post("/login")
    async def login(request: Request, password: str = Form("")):
        matches = await asyncio.to_thread(password_matches, password, load_config().web.password_hash)
        if not matches:
            await asyncio.sleep(WRONG_PASSWORD_DELAY)
            return site.part(request, "login.html", error=Text("Wrong password"))
        answer = RedirectResponse("/", status_code=303)
        answer.set_cookie(COOKIE, new_session(), httponly=True, samesite="strict")
        return answer

    @app.post("/language")
    def choose_language(request: Request, language: str = Form(...)):
        """Remembers the language and returns to the same page."""
        came_from = urlsplit(request.headers.get("Referer", ""))
        # Only the path is used, so the answer can never lead to another site.
        path = "/" + came_from.path.lstrip("/")
        answer = RedirectResponse(f"{path}?{came_from.query}" if came_from.query else path, status_code=303)
        if language in LANGUAGES:
            answer.set_cookie(LANGUAGE_COOKIE, language, max_age=ONE_YEAR, samesite="lax")
        return answer
