"""Small client for the Jellyfin API: check the connection, list libraries, rescan, refresh changed items."""

import base64
import json
import tempfile
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from . import stopping
from .artwork import COMMENT, COVER_TILES, read_comment, save_collage
from .describe import Description
from .network import Isolated, open_url
from .nfo import OURS, nfo_path, read_description, read_state
from .text import Text, message_of

TIMEOUT = 30
PAGE_SIZE = 500
SCAN_LIMIT_SECONDS = 900
SCAN_START_SECONDS = 30
SCAN_CHECK_SECONDS = 2
VIDEO_TYPES = "Movie,Video,Episode"
FOLDER_TYPES = "Folder,Series,Season"
FOLDER_NFO_NAMES = ("tvshow.nfo", "season.nfo")


class JellyfinError(Exception):
    """Jellyfin is not available or refused the request. The text is ready to be shown to the user."""


@dataclass(frozen=True)
class JellyfinLibrary:
    item_id: str
    name: str
    folders: list[str]
    collection_type: str


class Jellyfin:
    def __init__(self, url: str, api_key: str):
        self.url = url.rstrip("/")
        self.api_key = api_key

    def check(self) -> str:
        """Checks address and key. Returns the name and version of the server."""
        if not self.api_key:
            raise JellyfinError(Text("The API key is empty"))
        info = self._request("GET", "/System/Info")
        if not isinstance(info, dict) or "Version" not in info:
            raise JellyfinError(Text("The program at {url} is not Jellyfin", url=self.url))
        return f"{info.get('ServerName', 'Jellyfin')} {info['Version']}"

    def libraries(self) -> list[JellyfinLibrary]:
        libraries = []
        for item in self.library_settings():
            library = JellyfinLibrary(
                item_id=item.get("ItemId", ""),
                name=item.get("Name", ""),
                folders=item.get("Locations") or [],
                collection_type=item.get("CollectionType") or "mixed",
            )
            libraries.append(library)
        return libraries

    def library_settings(self) -> list[dict]:
        """Libraries with all their options, as Jellyfin gives them."""
        return self._request("GET", "/Library/VirtualFolders") or []

    def available_options(self, collection_type: str) -> dict:
        """Sources that this server can use for a type of library, plugins included."""
        query = urllib.parse.urlencode({"libraryContentType": collection_type, "isNewLibrary": "false"})
        return self._request("GET", f"/Libraries/AvailableOptions?{query}") or {}

    def save_library_options(self, library_id: str, options: dict) -> None:
        body = json.dumps({"Id": library_id, "LibraryOptions": options}).encode()
        self._request("POST", "/Library/VirtualFolders/LibraryOptions", body, "application/json")

    def scan_libraries(self) -> bool:
        """Starts a scan and waits for it. False when it takes longer than the limit."""
        finished_before = self._last_scan_end()
        self._request("POST", "/Library/Refresh")

        started_at = time.monotonic()
        was_running = False
        while time.monotonic() - started_at < SCAN_LIMIT_SECONDS:
            time.sleep(SCAN_CHECK_SECONDS)
            stopping.check()
            is_running = self._scan_task().get("State") == "Running"
            was_running = was_running or is_running
            has_new_result = self._last_scan_end() != finished_before
            waited_enough = time.monotonic() - started_at > SCAN_START_SECONDS
            if not is_running and (was_running or has_new_result or waited_enough):
                return True
        return False

    def refresh(self, paths: list[Path]) -> int:
        """Asks Jellyfin to read NFO files and pictures of these videos or folders again."""
        videos = self._items(VIDEO_TYPES)
        folders = self._items(FOLDER_TYPES)
        roots = self._library_roots()
        refreshed = 0
        for path in paths:
            video_id = find_item(videos, path, roots)
            folder_id = find_item(folders, path, roots)
            if video_id:
                self._update_item(video_id, nfo_path(path), with_tags=True)
                refreshed += 1
            elif folder_id:
                # Jellyfin copies the tags of a folder to every episode inside, so it takes them from the NFO.
                self._update_item(folder_id, folder_nfo(path), with_tags=False)
                refreshed += 1
        return refreshed

    def _library_roots(self) -> list[str]:
        roots = []
        for library in self.libraries():
            roots.extend(library.folders)
        return roots

    def _update_item(self, item_id: str, nfo: Path | None, with_tags: bool) -> None:
        if nfo is not None and read_state(nfo).owner == OURS:
            self._write_text(item_id, read_description(nfo), with_tags)
        self._ask_to_refresh(item_id)

    def _write_text(self, item_id: str, description: Description, with_tags: bool) -> None:
        """Jellyfin never writes over an old text by itself. Its "replace all" only empties the item."""
        users = self._request("GET", "/Users") or []
        if not users:
            return
        # The server wants the whole item back, otherwise it empties the fields that are missing.
        item = self._request("GET", f"/Items/{item_id}?userId={users[0]['Id']}")
        if not isinstance(item, dict):
            return
        item["Name"] = description.title or item.get("Name", "")
        item["Overview"] = description.plot
        item["Taglines"] = [description.tagline] if description.tagline else []
        item["Genres"] = description.genres
        if with_tags:
            item["Tags"] = description.tags
        self._request("POST", f"/Items/{item_id}", json.dumps(item).encode(), "application/json")

    def _ask_to_refresh(self, item_id: str) -> None:
        """Pictures, episode numbers and everything that is still empty. Nothing is replaced."""
        query = urllib.parse.urlencode(
            {
                "metadataRefreshMode": "FullRefresh",
                "imageRefreshMode": "FullRefresh",
                "replaceAllMetadata": "false",
                "replaceAllImages": "false",
            }
        )
        self._request("POST", f"/Items/{item_id}/Refresh?{query}")

    def update_collection_covers(self) -> int:
        """Covers of collections: posters of the four newest videos. Covers set by hand stay."""
        updated = 0
        for collection in self._query({"Recursive": "true", "IncludeItemTypes": "BoxSet"}):
            if self._update_collection_cover(collection["Id"]):
                updated += 1
        return updated

    def _update_collection_cover(self, collection_id: str) -> bool:
        newest = self._query(
            {
                "ParentId": collection_id,
                "Recursive": "true",
                "IncludeItemTypes": VIDEO_TYPES,
                "SortBy": "DateCreated",
                "SortOrder": "Descending",
                "ImageTypes": "Primary",
                "Limit": COVER_TILES,
            }
        )
        if not newest:
            return False
        # The note changes together with the four posters, so the same cover is not uploaded twice.
        note = ",".join(item.get("ImageTags", {}).get("Primary", item["Id"]) for item in newest)

        with tempfile.TemporaryDirectory(prefix="jvt_") as folder:
            current = self._download_primary(collection_id, Path(folder) / "current.jpg")
            if current:
                comment = read_comment(current)
                if not comment.startswith(COMMENT) or comment == COMMENT + f" {note}".encode():
                    return False

            posters = []
            for index, item in enumerate(newest):
                poster = self._download_primary(item["Id"], Path(folder) / f"poster_{index}.jpg")
                if poster:
                    posters.append(poster)
            if not posters:
                return False
            cover = save_collage(posters, Path(folder) / "cover.jpg", note)
            data = base64.b64encode(cover.read_bytes())
            self._request("POST", f"/Items/{collection_id}/Images/Primary", data, "image/jpeg")
        return True

    def _download_primary(self, item_id: str, target: Path) -> Path | None:
        try:
            data = self._send("GET", f"/Items/{item_id}/Images/Primary")
        except JellyfinError:
            # Most collections simply have no picture yet.
            return None
        target.write_bytes(data)
        return target

    def _items(self, types: str) -> list[dict]:
        """All items with their paths, page by page: a big library does not come in one answer."""
        items = []
        while True:
            page = self._query(
                {
                    "Recursive": "true",
                    "IncludeItemTypes": types,
                    "Fields": "Path",
                    "SortBy": "SortName",
                    "StartIndex": len(items),
                    "Limit": PAGE_SIZE,
                }
            )
            items.extend(page)
            if len(page) < PAGE_SIZE:
                return items

    def _query(self, parameters: dict) -> list[dict]:
        answer = self._request("GET", "/Items?" + urllib.parse.urlencode(parameters)) or {}
        return answer.get("Items", [])

    def _scan_task(self) -> dict:
        for task in self._request("GET", "/ScheduledTasks") or []:
            if task.get("Key") == "RefreshLibrary":
                return task
        return {}

    def _last_scan_end(self) -> str:
        result = self._scan_task().get("LastExecutionResult") or {}
        return result.get("EndTimeUtc", "")

    def _request(self, method: str, path: str, data: bytes | None = None, content_type: str = ""):
        body = self._send(method, path, data, content_type)
        if not body:
            return None
        try:
            return json.loads(body)
        except ValueError as error:
            raise JellyfinError(Text("The program at {url} is not Jellyfin", url=self.url)) from error

    def _send(self, method: str, path: str, data: bytes | None = None, content_type: str = "") -> bytes:
        if not self.url.startswith(("http://", "https://")):
            raise JellyfinError(Text("The address must begin with http:// or https://"))
        headers = {"Authorization": f'MediaBrowser Token="{self.api_key}"'}
        if content_type:
            headers["Content-Type"] = content_type
        try:
            request = urllib.request.Request(self.url + path, data=data, headers=headers, method=method)
            with open_url(request, TIMEOUT) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            if error.code in (401, 403):
                raise JellyfinError(Text("Jellyfin does not accept this API key, create a new one")) from error
            raise JellyfinError(
                Text("Jellyfin answered {code}: {reason}", code=error.code, reason=error.reason)
            ) from error
        except Isolated as error:
            raise JellyfinError(message_of(error)) from error
        except TimeoutError as error:
            raise JellyfinError(Text("Jellyfin did not answer in time")) from error
        except (OSError, ValueError) as error:
            raise JellyfinError(
                Text("Nothing answers at {url}. Check the address and that Jellyfin is running.", url=self.url)
            ) from error


def folder_nfo(folder: Path) -> Path | None:
    for name in FOLDER_NFO_NAMES:
        if (folder / name).is_file():
            return folder / name
    return None


def find_item(items: list[dict], path: Path, roots: list[str]) -> str | None:
    """Finds the item of this file or folder. None when it is not certain which one it is.

    In Docker Jellyfin sees other folders than we do (/media/Trips instead of /home/me/Trips),
    so the path inside the library is compared. The name of a file alone is never enough:
    S01E01.mkv may belong to another series, and its text would be written over.
    """
    our_parts = path_parts(path.resolve().as_posix())
    root_parts = [path_parts(root) for root in roots]
    found = []
    for item in items:
        needed = parts_to_compare(path_parts(item.get("Path") or ""), root_parts)
        if needed and our_parts[-len(needed) :] == needed:
            found.append(item["Id"])
    if len(found) != 1:
        return None
    return found[0]


def parts_to_compare(item_parts: list[str], roots: list[list[str]]) -> list[str]:
    """The path inside the library, but at least the name together with its folder."""
    root_length = 0
    for root in roots:
        if item_parts[: len(root)] == root:
            root_length = max(root_length, len(root))
    parts_inside = len(item_parts) - root_length
    return item_parts[-max(parts_inside, 2) :]


def path_parts(path: str) -> list[str]:
    return [part for part in same_letters(path).split("/") if part]


def same_letters(path: str) -> str:
    """macOS stores "й" as two characters, Linux as one. Windows uses backslashes."""
    return unicodedata.normalize("NFC", path).replace("\\", "/").lower()
