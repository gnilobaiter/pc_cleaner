from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Optional

from src.paths import (
    get_cleanup_variables,
    is_local_absolute_path,
    is_trusted_cleanup_path,
)

CleanupEntry = tuple[str, str, str, bool]


TARGETS_FILE = "cleanup_targets.json"
_VARIABLE = re.compile(r"%(\w+)%")


def _targets_path() -> Path:
    base = getattr(sys, "_MEIPASS", None)
    return Path(base) / "src" if base else Path(__file__).resolve().parent


def _expand(template: str, variables: dict[str, str]) -> str:
    unresolved = False

    def replace(match: re.Match[str]) -> str:
        nonlocal unresolved
        value = variables.get(match.group(1), "")
        unresolved = unresolved or not value
        return value

    expanded = _VARIABLE.sub(replace, template)
    return "" if unresolved else expanded


def _load_targets() -> list[dict]:
    payload = json.loads(_targets_path().joinpath(TARGETS_FILE).read_text("utf-8"))
    return [entry for group in payload["groups"] for entry in group["entries"]]


def _expand_entry(
    target: dict, variables: Optional[dict[str, str]] = None
) -> list[CleanupEntry]:
    path = _expand(
        target["path"], get_cleanup_variables() if variables is None else variables
    )
    if not path or not is_local_absolute_path(path):
        return []
    name = target["name"]
    description = target["description"]
    confirm = bool(target.get("confirm", False))
    if "*" not in path:
        return [(name, path, description, confirm)]

    base, _, pattern = path.partition("*")
    base_dir = Path(base)
    if not is_trusted_cleanup_path(str(base_dir)) or not base_dir.is_dir():
        return []
    try:
        matches = sorted(
            child / pattern.lstrip("\\/")
            for child in base_dir.iterdir()
            if is_trusted_cleanup_path(str(child)) and child.is_dir()
        )
    except OSError:
        return []
    return [
        (
            f"{name} ({match.relative_to(base_dir).parts[0]})",
            str(match),
            description,
            confirm,
        )
        for match in matches
        if is_trusted_cleanup_path(str(match), name) and match.is_dir()
    ]


def _build_entries() -> list[CleanupEntry]:
    variables = get_cleanup_variables()
    entries = [
        entry
        for target in _load_targets()
        for entry in _expand_entry(target, variables)
    ]
    seen_paths = {os.path.normcase(os.path.abspath(entry[1])) for entry in entries}
    extra_temp_entries: list[CleanupEntry] = []
    for variable in ("TEMP", "TMP"):
        value = os.getenv(variable, "")
        if not value or not is_local_absolute_path(value):
            continue
        normalized = os.path.normcase(os.path.abspath(value))
        if any(
            Path(existing) in (Path(normalized), *Path(normalized).parents)
            or Path(normalized) in Path(existing).parents
            for existing in seen_paths
        ):
            continue
        seen_paths.add(normalized)
        extra_temp_entries.append(
            (
                f"User Temp (%{variable}%)",
                value,
                f"Temporary files from the {variable} environment variable ({value})",
                True,
            )
        )

    user_temp_index = next(
        (index + 1 for index, entry in enumerate(entries) if entry[0] == "User Temp"),
        len(entries),
    )
    entries[user_temp_index:user_temp_index] = extra_temp_entries
    return entries


def get_temp_dirs() -> list[CleanupEntry]:
    trusted_entries = [
        entry
        for entry in _build_entries()
        if is_trusted_cleanup_path(entry[1], entry[0])
    ]
    return list(dict.fromkeys(trusted_entries))


def get_skipped_dirs() -> list[CleanupEntry]:
    return [
        entry
        for entry in dict.fromkeys(_build_entries())
        if not is_trusted_cleanup_path(entry[1], entry[0])
    ]
