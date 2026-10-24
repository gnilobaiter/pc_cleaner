from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from src.config import get_appdata_dir

PRESET_SCHEMA_VERSION = 1
MAX_PRESET_SIZE = 1024 * 1024

# Maps a schema version to the function that upgrades its payload to version + 1.
# When PRESET_SCHEMA_VERSION is bumped, register the migration from the old version
# here so presets saved by older releases keep working after an update.
MIGRATIONS: Dict[int, Callable[[Dict[str, Any]], Dict[str, Any]]] = {}


def _valid_choices(choices: Any) -> Dict[str, bool]:
    if not isinstance(choices, dict):
        return {}
    return {
        key: value
        for key, value in choices.items()
        if isinstance(key, str) and isinstance(value, bool)
    }


def migrate_payload(payload: Any) -> Optional[tuple[Dict[str, Any], Optional[str]]]:
    """Bring an older payload up to the current schema as far as possible.

    Returns (payload, outdated_from) where outdated_from describes the old schema, or
    None when the payload is current. Older presets are never rejected: without a
    registered migration the saved choices are used as they are. Unusable or newer
    payloads give None.
    """
    if not isinstance(payload, dict):
        return None
    version = payload.get("version")
    if version is None:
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
            if not self.path.is_file() or self.path.stat().st_size > MAX_PRESET_SIZE:
                return None
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, ValueError, RecursionError):
            return None

    def load(self) -> Optional[Dict[str, bool]]:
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

    def _preserve_newer_preset(self) -> None:
        """Keep a preset written by a newer release instead of silently overwriting it."""
        payload = self._read_payload()
        version = payload.get("version") if isinstance(payload, dict) else None
        if type(version) is not int or version <= PRESET_SCHEMA_VERSION:
            return
        backup = self.path.with_name(f"{self.path.stem}.v{version}.bak")
        if not backup.exists():
            try:
                shutil.copy2(str(self.path), str(backup))
            except OSError:
                pass

    def save(self, choices: Dict[str, bool]) -> bool:
        if not all(
            isinstance(key, str) and isinstance(value, bool)
            for key, value in choices.items()
        ):
            return False

        temporary_path: Optional[Path] = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._preserve_newer_preset()
            payload = {"version": PRESET_SCHEMA_VERSION, "choices": choices}
            with tempfile.NamedTemporaryFile(
                "w",
                encoding="utf-8",
                dir=str(self.path.parent),
                prefix="preset-",
                suffix=".tmp",
                delete=False,
            ) as temporary_file:
                json.dump(payload, temporary_file, indent=2, sort_keys=True)
                temporary_file.write("\n")
                temporary_path = Path(temporary_file.name)
            os.replace(str(temporary_path), str(self.path))
            return True
        except (OSError, TypeError, ValueError):
            if temporary_path is not None:
                try:
                    temporary_path.unlink(missing_ok=True)
                except OSError:
                    pass
            return False
