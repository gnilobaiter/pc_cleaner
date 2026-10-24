from __future__ import annotations

import ctypes
import json
import os
import re
import stat
import sys
from pathlib import Path
from typing import Tuple

# This version is used by GitHub Actions and the CLI.
VERSION = "v2.0.0"

CleanupEntry = Tuple[str, str, str, bool]


def _windows_directory() -> str:
    if os.name != "nt":
        return os.getenv("SystemRoot", "C:\\Windows")

    buffer = ctypes.create_unicode_buffer(260)
    if ctypes.windll.kernel32.GetWindowsDirectoryW(buffer, len(buffer)) == 0:
        raise OSError("Unable to determine the Windows directory")
    return buffer.value


def _known_folder(csidl: int, fallback_env: str) -> str:
    if os.name != "nt":
        return os.getenv(fallback_env, "")

    buffer = ctypes.create_unicode_buffer(260)
    if ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buffer) != 0:
        raise OSError("Unable to determine a Windows known folder")
    return buffer.value


def get_appdata_dir() -> Path:
    return Path(_known_folder(0x1A, "APPDATA"))


def get_trusted_roots() -> tuple[str, ...]:
    windows_dir = _windows_directory()
    return (
        windows_dir,
        _known_folder(0x28, "USERPROFILE"),
        _known_folder(0x1C, "LOCALAPPDATA"),
        _known_folder(0x1A, "APPDATA"),
        _known_folder(0x23, "PROGRAMDATA"),
    )


def is_reparse_free_path(path: str, trusted_root: str) -> bool:
    candidate = Path(os.path.abspath(path))
    root = Path(os.path.abspath(trusted_root))
    try:
        relative_parts = candidate.relative_to(root).parts
    except ValueError:
        return False

    current = root
    for part in relative_parts:
        current /= part
        try:
            path_stat = current.lstat()
        except FileNotFoundError:
            break
        except OSError:
            return False
        attributes = getattr(path_stat, "st_file_attributes", 0)
        if current.is_symlink() or attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            return False
    return True


def is_trusted_cleanup_path(path: str, name: str = "") -> bool:
    candidate = os.path.normcase(os.path.abspath(path))
    windows_dir = _windows_directory()
    system_drive = os.path.splitdrive(windows_dir)[0]
    special_paths = {
        "Windows.old": os.path.join(windows_dir, "..", "Windows.old"),
        "Recycle Bin": os.path.join(system_drive + os.sep, "$Recycle.Bin"),
    }
    if name in special_paths:
        expected = os.path.normcase(os.path.abspath(special_paths[name]))
        return candidate == expected and is_reparse_free_path(
            candidate, os.path.dirname(expected)
        )

    for root in get_trusted_roots():
        if not root:
            continue
        trusted_root = os.path.normcase(os.path.abspath(root))
        try:
            if os.path.commonpath(
                (candidate, trusted_root)
            ) == trusted_root and is_reparse_free_path(candidate, trusted_root):
                return True
        except ValueError:
            continue
    return False


TARGETS_FILE = "cleanup_targets.json"
_VARIABLE = re.compile(r"%(\w+)%")
_VARIABLE_DEFAULTS = {
    "SystemRoot": r"C:\Windows",
    "SystemDrive": "C:",
    "PROGRAMDATA": r"C:\ProgramData",
}


def _targets_path() -> Path:
    base = getattr(sys, "_MEIPASS", None)
    return Path(base) / "src" if base else Path(__file__).resolve().parent


def _expand(template: str) -> str:
    """Expand %VAR% placeholders; an unset variable yields "" so the entry is dropped."""
    unresolved = False

    def replace(match: re.Match[str]) -> str:
        nonlocal unresolved
        value = os.getenv(match.group(1)) or _VARIABLE_DEFAULTS.get(match.group(1), "")
        unresolved = unresolved or not value
        return value

    expanded = _VARIABLE.sub(replace, template)
    return "" if unresolved else expanded


def _load_targets() -> list[dict]:
    payload = json.loads(_targets_path().joinpath(TARGETS_FILE).read_text("utf-8"))
    return [entry for group in payload["groups"] for entry in group["entries"]]


def _expand_entry(target: dict) -> list[CleanupEntry]:
    path = _expand(target["path"])
    if not path:
        return []
    name = target["name"]
    description = target["description"]
    confirm = bool(target.get("confirm", False))
    if "*" not in path:
        return [(name, path, description, confirm)]

    base, _, pattern = path.partition("*")
    base_dir = Path(base)
    matches = sorted(base_dir.glob("*" + pattern.replace("\\", "/")))
    return [
        (
            f"{name} ({match.relative_to(base_dir).parts[0]})",
            str(match),
            description,
            confirm,
        )
        for match in matches
        if match.is_dir()
    ]


def _build_entries() -> list[CleanupEntry]:
    local_appdata = os.getenv("LOCALAPPDATA", "")
    user_temp = os.path.normcase(os.path.abspath(os.path.join(local_appdata, "Temp")))
    extra_temp_entries: list[CleanupEntry] = []
    for variable in ("TEMP", "TMP"):
        value = os.getenv(variable, "")
        normalized = os.path.normcase(os.path.abspath(value)) if value else ""
        if not normalized or normalized == user_temp:
            continue
        user_temp = normalized
        extra_temp_entries.append(
            (
                f"User Temp (%{variable}%)",
                value,
                f"Temporary files from the {variable} environment variable",
                False,
            )
        )

    entries: list[CleanupEntry] = []
    for target in _load_targets():
        entries.extend(_expand_entry(target))
        if target["name"] == "User Temp":
            entries.extend(extra_temp_entries)
    return entries


def get_temp_dirs() -> list[CleanupEntry]:
    trusted_entries = [
        entry
        for entry in _build_entries()
        if is_trusted_cleanup_path(entry[1], entry[0])
    ]
    return list(dict.fromkeys(trusted_entries))


def get_skipped_dirs() -> list[CleanupEntry]:
    """Existing cleanup targets rejected by the trust check (outside trusted roots
    or behind a junction/symlink), so they are reported instead of silently lost."""
    return [
        entry
        for entry in dict.fromkeys(_build_entries())
        if os.path.isdir(entry[1]) and not is_trusted_cleanup_path(entry[1], entry[0])
    ]
