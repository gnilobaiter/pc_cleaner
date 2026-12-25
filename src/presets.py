from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Callable, Optional
from uuid import uuid4

from src.paths import get_appdata_dir
from src.windows_fs import hold_path, read_local_file, write_local_file

PRESET_SCHEMA_VERSION = 1
MAX_PRESET_SIZE = 1024 * 1024

# Maps a schema version to the function that upgrades its payload to version + 1.
# When PRESET_SCHEMA_VERSION is bumped, register the migration from the old version
# here so presets saved by older releases keep working after an update.
MIGRATIONS: dict[int, Callable[[dict[str, Any]], dict[str, Any]]] = {}


def _valid_choices(choices: Any) -> dict[str, bool]:
    if not isinstance(choices, dict):
        return {}
    return {
        key: value
        for key, value in choices.items()
        if isinstance(key, str) and isinstance(value, bool)
    }


def migrate_payload(payload: Any) -> Optional[tuple[dict[str, Any], Optional[str]]]:
    """Bring an older payload up to the current schema as far as possible.

    Returns (payload, outdated_from) where outdated_from describes the old schema, or
    None when the payload is current. Older presets are never rejected: without a
    registered migration the saved choices are used as they are. Unusable or newer
    payloads give None.
    """
    if not isinstance(payload, dict):
        return None
    version = payload.get("version")
    if "version" not in payload:
        # Legacy file without a version: {"choices": {...}} or a flat {key: bool} map.
        if "choices" not in payload and payload:
            payload = {"choices": payload}
        version = 0
    if type(version) is not int or version < 0 or version > PRESET_SCHEMA_VERSION:
        return None
    if version == PRESET_SCHEMA_VERSION:
        return payload, None

    outdated_from = f"v{version}" if version else "unversioned"
    while version < PRESET_SCHEMA_VERSION:
        migrate = MIGRATIONS.get(version)
        if migrate is None:
            break
        try:
            migrated = migrate(payload)
        except Exception:  # noqa: BLE001
            break
        if not isinstance(migrated, dict):
            break
        payload = migrated
        version += 1
    return payload, outdated_from


def cleanup_choice_key(name: str, path: str) -> str:
    return f"cleanup:{name}:{os.path.normcase(os.path.abspath(path))}"


class PresetStore:
    def __init__(self, path: Optional[Path] = None):
        self.path = path or get_appdata_dir() / "PC_CLEANER" / "preset.json"
        self.warning: Optional[str] = None

    def _read_payload(self) -> Any:
        try:
            with hold_path(self.path.parent) as parent:
                return json.loads(
                    read_local_file(self.path, MAX_PRESET_SIZE, parent).decode("utf-8")
                )
        except (OSError, UnicodeError, ValueError, RecursionError):
            return None

    def load(self) -> Optional[dict[str, bool]]:
        self.warning = None
        migrated = migrate_payload(self._read_payload())
        if migrated is None:
            return None
        payload, outdated_from = migrated
        raw_choices = payload.get("choices")
        if not isinstance(raw_choices, dict):
            return None
        choices = _valid_choices(raw_choices)
        # Drop individual bad entries, but reject a file with nothing usable in it.
        if raw_choices and not choices:
            return None
        if outdated_from is not None:
            self.warning = (
                f"The saved preset uses an older schema ({outdated_from}, current "
                f"v{PRESET_SCHEMA_VERSION}); it was loaded and will be upgraded "
                "when saved"
            )
        return choices

    def _preserve_newer_preset(self, parent: int) -> None:
        try:
            raw = read_local_file(self.path, MAX_PRESET_SIZE, parent)
        except FileNotFoundError:
            return
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeError, ValueError, RecursionError):
            return
        version = payload.get("version") if isinstance(payload, dict) else None
        if type(version) is not int or version <= PRESET_SCHEMA_VERSION:
            return
        backup = self.path.with_name(f"{self.path.stem}.v{version}.bak")
        try:
            write_local_file(parent, backup.name, raw, max_size=MAX_PRESET_SIZE)
        except FileExistsError:
            if read_local_file(backup, MAX_PRESET_SIZE, parent) != raw:
                raise OSError("Existing preset backup differs from the original")

    def save(self, choices: dict[str, bool]) -> bool:
        if not all(
            isinstance(key, str) and isinstance(value, bool)
            for key, value in choices.items()
        ):
            return False

        try:
            payload = {"version": PRESET_SCHEMA_VERSION, "choices": choices}
            data = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode(
                "utf-8"
            )
            if len(data) > MAX_PRESET_SIZE:
                return False
            with hold_path(self.path.parent, create=True) as parent:
                self._preserve_newer_preset(parent)
                write_local_file(
                    parent,
                    f"preset-{uuid4().hex}.tmp",
                    data,
                    replace=self.path.name,
                    max_size=MAX_PRESET_SIZE,
                )
            return True
        except (OSError, TypeError, ValueError):
            return False
