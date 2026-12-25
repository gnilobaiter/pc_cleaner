from __future__ import annotations

import ctypes
from pathlib import Path
from typing import Callable

from src.utils import print_status

SHERB_NOCONFIRMATION = 0x00000001
SHERB_NOPROGRESSUI = 0x00000002
SHERB_NOSOUND = 0x00000004
LOCAL_DRIVE_TYPES = {2, 3, 6}


class RecycleBinInfo(ctypes.Structure):
    _pack_ = 1 if ctypes.sizeof(ctypes.c_void_p) == 4 else 8
    _fields_ = [
        ("cbSize", ctypes.c_ulong),
        ("i64Size", ctypes.c_longlong),
        ("i64NumItems", ctypes.c_longlong),
    ]


def get_free_bytes(path: Path | str) -> int:
    free_bytes = ctypes.c_ulonglong(0)
    result = ctypes.windll.kernel32.GetDiskFreeSpaceExW(
        str(path), ctypes.byref(free_bytes), None, None
    )
    if not result:
        raise ctypes.WinError()
    return free_bytes.value


class RecycleBinCleaner:
    def __init__(
        self, dry_run: bool = False, status: Callable[..., None] = print_status
    ):
        self.dry_run = dry_run
        self.print_status = status

    @staticmethod
    def _shell32():
        return ctypes.windll.shell32

    @staticmethod
    def _kernel32():
        return ctypes.windll.kernel32

    @classmethod
    def get_local_drive_roots(cls) -> list[str]:
        kernel32 = cls._kernel32()
        drive_mask = kernel32.GetLogicalDrives()
        if drive_mask == 0:
            raise OSError("GetLogicalDrives failed")

        roots = []
        for index in range(26):
            if drive_mask & (1 << index):
                root = f"{chr(ord('A') + index)}:\\"
                if kernel32.GetDriveTypeW(root) in LOCAL_DRIVE_TYPES:
                    roots.append(root)
        return roots

    @staticmethod
    def _hresult(value: int) -> str:
        return f"0x{value & 0xFFFFFFFF:08X}"

    def clear_recycle_bin(self) -> int:
        shell32 = self._shell32()
        flags = SHERB_NOCONFIRMATION | SHERB_NOPROGRESSUI | SHERB_NOSOUND
        deleted_size = 0
        queried_drives = 0

        for root in self.get_local_drive_roots():
            recycle_bin_info = RecycleBinInfo()
            recycle_bin_info.cbSize = ctypes.sizeof(RecycleBinInfo)
            query_result = shell32.SHQueryRecycleBinW(
                root, ctypes.byref(recycle_bin_info)
            )
            if query_result != 0:
                self.print_status(
                    f"Could not inspect Recycle Bin on {root} "
                    f"(HRESULT {self._hresult(query_result)})",
                    error=True,
                    emoji="[❗]",
                )
                continue

            queried_drives += 1
            if self.dry_run:
                deleted_size += recycle_bin_info.i64Size
                continue
            if recycle_bin_info.i64NumItems == 0:
                continue

            try:
                free_before = get_free_bytes(root)
            except OSError:
                free_before = None

            empty_result = shell32.SHEmptyRecycleBinW(None, root, flags)
            if empty_result == 0:
                if free_before is None:
                    deleted_size += recycle_bin_info.i64Size
                else:
                    try:
                        free_after = get_free_bytes(root)
                        deleted_size += max(0, free_after - free_before)
                    except OSError:
                        deleted_size += recycle_bin_info.i64Size
            else:
                self.print_status(
                    f"Could not empty Recycle Bin on {root} "
                    f"(HRESULT {self._hresult(empty_result)})",
                    error=True,
                    emoji="[❗]",
                )

        if queried_drives == 0:
            raise OSError("No local Recycle Bins could be inspected")
        return deleted_size
