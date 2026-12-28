"""Optional search outside: a short text about the video from Wikipedia or TMDb, as a hint for the model.

Off by default, because the words of the query leave this computer: the cleaned name of the file
or series, and in two passes a few words the model chose. Frames and videos are never sent.
"""

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from .config import LookupSettings
from .library import Episode
from .network import open_url

TIMEOUT = 10
LONGEST_TEXT = 1200
USER_AGENT = "jellyfin-vision-tagger (self-hosted metadata tool)"
WIKIPEDIA = "https://{code}.wikipedia.org/w/api.php"
TMDB = "https://api.themoviedb.org/3"
# A name of a camera file says nothing to a search: IMG_2041, VID 20240715, 00012, DSC0001
CAMERA_NAME = re.compile(r"^(?:img|vid|dsc|dscn|mvi|gopr|gh|gx|pxl|video|clip|movie)?[\W_\d]*$", re.I)


@dataclass(frozen=True)
class Found:
    title: str
    text: str
    # "Wikipedia" or "TMDb"
    source: str


def look_up(words: str, episode: Episode | None, settings: LookupSettings) -> Found | None:
    """The first good answer, or None. A search that fails never stops the work."""
    words = words.strip()
    if not settings.enabled or not words or CAMERA_NAME.match(words):
        return None
    if settings.tmdb_key:
        found = quietly(search_tmdb, words, episode, settings)
        if found:
            return found
    return quietly(search_wikipedia, words, episode, settings)


def quietly(search, words: str, episode: Episode | None, settings: LookupSettings) -> Found | None:
    try:
        return search(words, episode, settings)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def search_tmdb(words: str, episode: Episode | None, settings: LookupSettings) -> Found | None:
    kind = "tv" if episode else "multi"
    results = ask_tmdb(f"/search/{kind}", {"query": words}, settings)["results"]
    for result in results[:5]:
        title = result.get("title") or result.get("name") or ""
        if not is_same_name(title, words):
            continue
        text = result.get("overview") or ""
        if episode:
            path = f"/tv/{result['id']}/season/{episode.season}/episode/{episode.number}"
            details = ask_tmdb(path, {}, settings)
            title = f"{title}: {details.get('name') or episode.code}"
            text = details.get("overview") or text
        if text:
            return Found(title, text[:LONGEST_TEXT], "TMDb")
    return None


def ask_tmdb(path: str, query: dict, settings: LookupSettings) -> dict:
    headers = {}
    if settings.tmdb_key.startswith("ey"):
        # The long "read access token" goes into a header, the short key into the address.
        headers["Authorization"] = f"Bearer {settings.tmdb_key}"
    else:
        query = {**query, "api_key": settings.tmdb_key}
    return read_json(f"{TMDB}{path}?{urllib.parse.urlencode(query)}", headers)


def search_wikipedia(words: str, episode: Episode | None, settings: LookupSettings) -> Found | None:
    code = settings.wikipedia if re.fullmatch(r"[a-z-]{2,12}", settings.wikipedia) else "en"
    query = {
        "action": "query",
        "format": "json",
        "formatversion": "2",
        "generator": "search",
        "gsrsearch": words,
        "gsrlimit": "5",
        "prop": "extracts",
        "exintro": "1",
        "explaintext": "1",
        "exlimit": "5",
    }
    answer = read_json(f"{WIKIPEDIA.format(code=code)}?{urllib.parse.urlencode(query)}", {})
    pages = answer.get("query", {}).get("pages", [])
    for page in sorted(pages, key=lambda page: page.get("index", 0)):
        text = (page.get("extract") or "").strip()
        if text and is_same_name(page["title"], words):
            return Found(page["title"], text[:LONGEST_TEXT], "Wikipedia")
    return None


def is_same_name(found: str, wanted: str) -> bool:
    """A search always finds something. Only a title made of the wanted words is accepted."""
    found_words = words_of(re.sub(r"\([^)]*\)", " ", found))
    wanted_words = words_of(wanted)
    return bool(found_words) and found_words <= wanted_words and len(found_words) * 2 >= len(wanted_words)


def words_of(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.lower()))


def read_json(address: str, headers: dict) -> dict:
    request = urllib.request.Request(address, headers={"User-Agent": USER_AGENT, **headers})
    with open_url(request, TIMEOUT) as response:
        return json.loads(response.read())
