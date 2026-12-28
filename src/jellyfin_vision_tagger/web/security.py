"""Who may use the admin page.

Without a password the page works only on this computer. For any other address a password is required.
"""

import re
import secrets
from urllib.parse import urlsplit

from fastapi import Request
from fastapi.responses import PlainTextResponse, RedirectResponse, Response

from ..config import load_config

COOKIE = "jvt_session"
HOST_HEADER = re.compile(r"(?P<name>[A-Za-z0-9.-]+|\[[0-9A-Fa-f:]+\])(?::\d{1,5})?")
LOCAL_NAMES = {"127.0.0.1", "localhost", "::1"}

# Sessions live in memory: a restart signs everybody out.
sessions: set[str] = set()


def is_local(host: str) -> bool:
    return host in LOCAL_NAMES


def new_session() -> str:
    token = secrets.token_urlsafe(32)
    sessions.add(token)
    return token


def check_request(request: Request) -> Response | None:
    """An answer that stops the request, or None when it may go on."""
    if request.method != "GET" and not comes_from_this_page(request):
        return PlainTextResponse("This request came from another site", status_code=403)

    if not load_config().web.password_hash:
        # Another site can point its own name at 127.0.0.1. The name in the request gives it away.
        if not is_local(name_in_host_header(request)):
            return PlainTextResponse("Set a password to open this page by another name", status_code=403)
        return None

    if is_open_path(request.scope["path"]) or request.cookies.get(COOKIE) in sessions:
        return None
    if request.headers.get("HX-Request"):
        return Response(headers={"HX-Redirect": "/login"})
    return RedirectResponse("/login", status_code=303)


def is_open_path(path: str) -> bool:
    """path must be the one the router works with. request.url is built from the Host header, which can be forged."""
    return path == "/login" or path.startswith("/static/")


def name_in_host_header(request: Request) -> str:
    """The name without the port, an empty string when the header is not a plain name."""
    match = HOST_HEADER.fullmatch(request.headers.get("Host", ""))
    return match["name"].strip("[]").lower() if match else ""


def comes_from_this_page(request: Request) -> bool:
    origin = request.headers.get("Origin")
    if origin:
        return urlsplit(origin).netloc == request.headers.get("Host")
    # Not a browser: curl and scripts send neither of the two headers.
    return request.headers.get("Sec-Fetch-Site", "none") in ("same-origin", "none")
