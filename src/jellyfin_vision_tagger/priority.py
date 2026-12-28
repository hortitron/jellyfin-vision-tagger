"""Makes our NFO files and pictures more important than data from the internet, for one Jellyfin library.

First plan_priority() tells what would change, then apply_priority() does it.
The old settings are kept in a file, restore() puts them back.
"""

import copy
import json
import re
from dataclasses import dataclass
from pathlib import Path

from .config import home_folder
from .jellyfin import Jellyfin, JellyfinError
from .text import Text

NFO = "Nfo"
# They make pictures from the video itself, so they are not internet sources.
OFFLINE_IMAGE_SOURCES = {"Embedded Image Extractor", "Screen Grabber"}


@dataclass(frozen=True)
class PriorityPlan:
    library_id: str
    library_name: str
    old_options: dict
    new_options: dict
    # Sentences for the user. Empty when nothing has to change.
    changes: list[str]


def plan_priority(jellyfin: Jellyfin, library_id: str, without_internet: bool) -> PriorityPlan:
    library = find_library(jellyfin, library_id)
    old_options = library["LibraryOptions"]
    new_options = copy.deepcopy(old_options)
    changes = read_nfo_first(new_options)
    changes += keep_nfo_files(new_options)
    if without_internet:
        available = jellyfin.available_options(library.get("CollectionType") or "")
        changes += turn_off_internet(new_options, available)
    return PriorityPlan(library_id, library["Name"], old_options, new_options, changes)


def apply_priority(jellyfin: Jellyfin, server_id: str, plan: PriorityPlan) -> None:
    backup = backup_path(server_id, plan.library_id)
    # After a second change the file must still hold the settings from before the first one.
    if not backup.exists():
        backup.parent.mkdir(parents=True, exist_ok=True)
        backup.write_text(json.dumps(plan.old_options, ensure_ascii=False, indent=2), encoding="utf-8")
    jellyfin.save_library_options(plan.library_id, plan.new_options)


def restore(jellyfin: Jellyfin, server_id: str, library_id: str) -> None:
    backup = backup_path(server_id, library_id)
    if not backup.exists():
        raise JellyfinError(Text("There are no saved settings for this library"))
    jellyfin.save_library_options(library_id, json.loads(backup.read_text(encoding="utf-8")))
    backup.unlink()


def has_backup(server_id: str, library_id: str) -> bool:
    return is_library_id(library_id) and backup_path(server_id, library_id).exists()


def is_library_id(text: str) -> bool:
    return re.fullmatch(r"[0-9a-fA-F-]{32,36}", text) is not None


def backup_path(server_id: str, library_id: str) -> Path:
    """Two servers may use the same id for libraries with the same name, so each server has its own folder."""
    if not is_library_id(library_id):
        raise JellyfinError("This is not an id of a Jellyfin library")
    return home_folder() / "jellyfin-backup" / server_id / f"{library_id}.json"


def find_library(jellyfin: Jellyfin, library_id: str) -> dict:
    for library in jellyfin.library_settings():
        if library.get("ItemId") == library_id:
            return library
    raise JellyfinError(Text("This library is no longer in Jellyfin"))


def read_nfo_first(options: dict) -> list[str]:
    changes = []
    disabled = options.get("DisabledLocalMetadataReaders") or []
    if NFO in disabled:
        options["DisabledLocalMetadataReaders"] = [name for name in disabled if name != NFO]
        changes.append(Text("Jellyfin will read NFO files again: now it ignores them"))

    order = options.get("LocalMetadataReaderOrder") or []
    if order[:1] != [NFO]:
        options["LocalMetadataReaderOrder"] = [NFO, *[name for name in order if name != NFO]]
        changes.append(Text("NFO files become the first source of titles and descriptions"))
    return changes


def keep_nfo_files(options: dict) -> list[str]:
    changes = []
    # Without a list Jellyfin still rewrites an existing NFO after a manual edit. An empty list forbids it.
    if options.get("MetadataSavers") != []:
        options["MetadataSavers"] = []
        changes.append(Text("Jellyfin will not write its own data over the NFO files"))
    if options.get("SaveLocalMetadata"):
        options["SaveLocalMetadata"] = False
        changes.append(Text("Jellyfin will not save its own pictures next to the videos"))
    return changes


def turn_off_internet(options: dict, available: dict) -> list[str]:
    """Without a list for a type Jellyfin uses every source, so each type gets its own list."""
    current_types = {item["Type"]: item for item in options.get("TypeOptions") or []}
    names = set()
    for item in available.get("TypeOptions") or []:
        type_options = current_types.setdefault(item["Type"], {"Type": item["Type"]})
        all_images = [source["Name"] for source in item.get("ImageFetchers") or []]
        all_texts = [source["Name"] for source in item.get("MetadataFetchers") or []]
        used_images = type_options.get("ImageFetchers", all_images)
        used_texts = type_options.get("MetadataFetchers", all_texts)

        offline_images = [name for name in used_images if name in OFFLINE_IMAGE_SOURCES]
        names.update(used_texts)
        names.update(name for name in used_images if name not in OFFLINE_IMAGE_SOURCES)
        type_options["ImageFetchers"] = offline_images
        type_options["MetadataFetchers"] = []
    if not names:
        return []
    options["TypeOptions"] = list(current_types.values())
    return [Text("Internet sources are turned off for this library: {names}", names=", ".join(sorted(names)))]
