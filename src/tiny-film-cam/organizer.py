"""Logical photo folders; never rename captures or separate saved looks."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4


class OrganizerError(ValueError):
    """Invalid organizer operation."""


class OrganizerStorageError(OSError):
    """Unreadable organizer state; do not overwrite it."""


def capture_clock(relative_path: str, modified: float) -> datetime:
    # The camera names captures with its local clock. Saved looks keep the
    # timestamp, but their mtime may differ by a few nanoseconds.
    prefix = Path(relative_path).name[:15]
    try:
        return datetime.strptime(prefix, "%Y%m%d-%H%M%S")
    except ValueError:
        return datetime.fromtimestamp(modified)


def capture_families(images: list[dict]) -> dict[str, dict]:
    """Keep the original and all its generated looks in a single group."""
    groups = defaultdict(list)
    for image in images:
        if image["media_type"] != "image":
            continue
        key = image["filter_source"] or image["relative_path"]
        groups[key].append(image)
    result = {}
    for key, looks in groups.items():
        original = next((item for item in looks if item["relative_path"] == key), None)
        cover = original or looks[0]
        clock = capture_clock(key, float(cover["modified_unix"]))
        result[key] = {
            "id": key,
            "date": clock.strftime("%Y-%m-%d"),
            "time": clock.strftime("%H:%M:%S"),
            "thumbnail_url": cover["thumbnail_url"],
            "looks": [
                {
                    "path": item["relative_path"],
                    "filename": item["filename"],
                    "view_url": item["view_url"],
                    "photo_filter": item["photo_filter"],
                }
                for item in sorted(looks, key=lambda item: item["relative_path"] != key)
            ],
        }
    return dict(sorted(result.items(), key=lambda pair: (
        pair[1]["date"], pair[1]["time"], pair[0]
    ), reverse=True))


class PhotoFolders:
    """Store a photo family's folder in a small atomic JSON file.

    Callers serialize operations with the same lock used for gallery deletes
    and look generation. Folder IDs are never used to construct file paths.
    """

    def __init__(self, root: Path):
        self.path = root / ".photo-folders.json"

    def read(self) -> dict:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {"folders": {}, "membership": {}}
        except (ValueError, OSError) as exc:
            raise OrganizerStorageError("Could not read photo folders.") from exc
        if (
            not isinstance(raw, dict)
            or not isinstance(raw.get("folders"), dict)
            or not isinstance(raw.get("membership"), dict)
            or not all(isinstance(k, str) and isinstance(v, str) for k, v in raw["folders"].items())
            or not all(isinstance(k, str) and isinstance(v, str) for k, v in raw["membership"].items())
        ):
            raise OrganizerStorageError("Photo folders file is invalid.")
        return raw

    def write(self, state: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(
            dir=self.path.parent, prefix=".photo-folders-", mode="w",
            encoding="utf-8", delete=False,
        ) as temp:
            temporary = Path(temp.name)
            try:
                json.dump(state, temp, ensure_ascii=False, sort_keys=True)
                temp.close()
                temporary.replace(self.path)
            finally:
                temporary.unlink(missing_ok=True)

    @staticmethod
    def prune(state: dict, families: dict) -> None:
        state["membership"] = {
            key: folder
            for key, folder in state["membership"].items()
            if key in families and folder in state["folders"]
        }

    def snapshot(self, families: dict) -> dict:
        state = self.read()
        self.prune(state, families)
        membership = state["membership"]
        counts = defaultdict(int)
        for folder in membership.values():
            counts[folder] += 1
        return {
            "folders": [
                {"id": key, "name": name, "count": counts[key]}
                for key, name in sorted(state["folders"].items(), key=lambda pair: pair[1].casefold())
            ],
            "photos": [
                {**family, "folder": membership.get(key)}
                for key, family in families.items()
            ],
        }

    @staticmethod
    def selected(payload: dict, families: dict) -> list[str]:
        keys = payload.get("photos")
        if not isinstance(keys, list) or not keys or not all(isinstance(key, str) for key in keys):
            raise OrganizerError("Select at least one photo.")
        if any(key not in families for key in keys):
            raise OrganizerError("Some photos changed. Refresh and select again.")
        return list(dict.fromkeys(keys))

    @staticmethod
    def folder_name(value: object, state: dict) -> str:
        if not isinstance(value, str):
            raise OrganizerError("Enter a folder name.")
        name = value.strip()
        if not name or len(name) > 64 or re.search(r"[\x00-\x1f\x7f]", name):
            raise OrganizerError("Enter a folder name up to 64 characters.")
        if any(existing.casefold() == name.casefold() for existing in state["folders"].values()):
            raise OrganizerError("A folder already has that name.")
        return name

    def change(self, payload: dict, families: dict) -> dict:
        state = self.read()
        self.prune(state, families)
        action = payload.get("action")
        folders, membership = state["folders"], state["membership"]
        if action == "create":
            folder = uuid4().hex
            folders[folder] = self.folder_name(payload.get("name"), state)
            if payload.get("photos"):
                for key in self.selected(payload, families):
                    membership[key] = folder
        elif action == "move":
            folder = payload.get("folder")
            if folder is not None and (not isinstance(folder, str) or folder not in folders):
                raise OrganizerError("Folder no longer exists.")
            for key in self.selected(payload, families):
                if folder is None:
                    membership.pop(key, None)
                else:
                    membership[key] = folder
        elif action == "remove_folder":
            folder = payload.get("folder")
            if not isinstance(folder, str) or folder not in folders:
                raise OrganizerError("Folder no longer exists.")
            folders.pop(folder)
            self.prune(state, families)
        else:
            raise OrganizerError("Unknown folder action.")
        self.write(state)
        return self.snapshot(families)
