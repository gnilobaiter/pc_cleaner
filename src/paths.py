from __future__ import annotations

import ctypes
import os
import stat
import sys
from pathlib import Path
from typing import Optional


def _windows_directory() -> str:
    buffer = ctypes.create_unicode_buffer(260)
    if ctypes.windll.kernel32.GetWindowsDirectoryW(buffer, len(buffer)) == 0:
        raise OSError("Unable to determine the Windows directory")
    return buffer.value


def _known_folder(csidl: int) -> str:
    buffer = ctypes.create_unicode_buffer(260)
    if ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buffer) != 0:
        raise OSError("Unable to determine a Windows known folder")
    return buffer.value


def get_appdata_dir() -> Path:
    return Path(_known_folder(0x1A))


def get_cleanup_variables() -> dict[str, str]:
    windows_dir = _windows_directory()
    return {
        "SystemRoot": windows_dir,
        "SystemDrive": os.path.splitdrive(windows_dir)[0],
        "USERPROFILE": _known_folder(0x28),
        "LOCALAPPDATA": _known_folder(0x1C),
        "APPDATA": _known_folder(0x1A),
        "PROGRAMDATA": _known_folder(0x23),
    }


def get_system_directory() -> Path:
    return Path(_windows_directory()) / "System32"


def get_trusted_roots() -> tuple[str, ...]:
    return tuple(
        value for key, value in get_cleanup_variables().items() if key != "SystemDrive"
    )


def is_local_absolute_path(path: str) -> bool:
    drive, _ = os.path.splitdrive(path)
    if len(drive) != 2 or drive[1] != ":" or not Path(path).is_absolute():
        return False
    if any(
        part.endswith((".", " ")) for part in Path(os.path.normpath(path)).parts[1:]
    ):
        return False
    return ctypes.windll.kernel32.GetDriveTypeW(drive + "\\") in {2, 3, 6}


def get_active_bundle_path() -> Optional[str]:
    bundle = getattr(sys, "_MEIPASS", None)
    return os.path.normcase(os.path.realpath(bundle)) if bundle else None


def is_active_bundle_path(path: str) -> bool:
    bundle = get_active_bundle_path()
    if bundle is None:
        return False
    try:
        Path(os.path.realpath(path)).relative_to(Path(bundle))
    except ValueError:
        return False
    return True


def is_reparse_free_path(path: str, trusted_root: str) -> bool:
    candidate = Path(os.path.abspath(path))
    root = Path(os.path.abspath(trusted_root))
    try:
        candidate.relative_to(root)
    except ValueError:
        return False

    for current in (*reversed(candidate.parents), candidate):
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
    if not is_local_absolute_path(path):
        return False
    candidate = os.path.normcase(os.path.abspath(path))
    windows_dir = _windows_directory()
    system_drive = os.path.splitdrive(windows_dir)[0]
    special_paths = {
        "Windows.old": os.path.join(windows_dir, "..", "Windows.old"),
        "Recycle Bin": os.path.join(system_drive + os.sep, "$Recycle.Bin"),
    }
    if name in special_paths:
        expected = os.path.normcase(os.path.abspath(special_paths[name]))
        return (
            candidate == expected
            and is_reparse_free_path(candidate, os.path.dirname(expected))
            and not is_active_bundle_path(candidate)
        )

    roots = {
        os.path.normcase(os.path.abspath(root)) for root in get_trusted_roots() if root
    }
    if candidate in roots:
        return False
    if name.startswith("User Temp (%") and Path(candidate).name not in {"temp", "tmp"}:
        return False
    for trusted_root in roots:
        try:
            if os.path.commonpath(
                (candidate, trusted_root)
            ) == trusted_root and is_reparse_free_path(candidate, trusted_root):
                return not is_active_bundle_path(candidate)
        except ValueError:
            continue
    return False
