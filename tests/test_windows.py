import ctypes
from pathlib import Path
from unittest.mock import Mock, call

import pytest

from src.cleanup.windows import (
    SHERB_NOCONFIRMATION,
    SHERB_NOPROGRESSUI,
    SHERB_NOSOUND,
    RecycleBinCleaner,
    RecycleBinInfo,
    get_free_bytes,
)


def test_recycle_bin_info_matches_windows_sdk_layout():
    if ctypes.sizeof(ctypes.c_void_p) == 4:
        assert ctypes.sizeof(RecycleBinInfo) == 20
        assert RecycleBinInfo.i64Size.offset == 4
        assert RecycleBinInfo.i64NumItems.offset == 12
    else:
        assert ctypes.sizeof(RecycleBinInfo) == 24
        assert RecycleBinInfo.i64Size.offset == 8
        assert RecycleBinInfo.i64NumItems.offset == 16


def test_get_free_bytes_returns_real_value_for_existing_drive():
    free_bytes = get_free_bytes(Path("C:\\"))

    assert isinstance(free_bytes, int)
    assert free_bytes >= 0


def test_get_free_bytes_raises_for_invalid_path():
    with pytest.raises(OSError):
        get_free_bytes(Path("Q:\\definitely-not-a-real-drive-xyz\\"))


def test_get_local_drive_roots_filters_non_local_drives(monkeypatch):
    kernel32 = Mock()
    kernel32.GetLogicalDrives.return_value = (1 << 2) | (1 << 3) | (1 << 4)
    kernel32.GetDriveTypeW.side_effect = lambda root: {
        "C:\\": 3,
        "D:\\": 2,
        "E:\\": 4,
    }[root]
    monkeypatch.setattr(RecycleBinCleaner, "_kernel32", lambda: kernel32)

    assert RecycleBinCleaner.get_local_drive_roots() == ["C:\\", "D:\\"]


def test_get_local_drive_roots_reports_api_failure(monkeypatch):
    kernel32 = Mock()
    kernel32.GetLogicalDrives.return_value = 0
    monkeypatch.setattr(RecycleBinCleaner, "_kernel32", lambda: kernel32)

    with pytest.raises(OSError, match="GetLogicalDrives"):
        RecycleBinCleaner.get_local_drive_roots()


def test_recycle_bin_cleans_each_local_drive_and_reports_total(monkeypatch):
    shell32 = Mock()

    def query_drive(root, info_pointer):
        size, items = {"C:\\": (4096, 2), "D:\\": (2048, 1)}[root]
        info_pointer._obj.i64Size = size
        info_pointer._obj.i64NumItems = items
        return 0

    shell32.SHQueryRecycleBinW.side_effect = query_drive
    shell32.SHEmptyRecycleBinW.return_value = 0
    cleaner = RecycleBinCleaner()
    monkeypatch.setattr(cleaner, "_shell32", lambda: shell32)
    monkeypatch.setattr(cleaner, "get_local_drive_roots", lambda: ["C:\\", "D:\\"])
    monkeypatch.setattr(
        "src.cleanup.windows.get_free_bytes",
        Mock(side_effect=[500_000, 504_096, 900_000, 902_048]),
    )

    assert cleaner.clear_recycle_bin() == 6144
    flags = SHERB_NOCONFIRMATION | SHERB_NOPROGRESSUI | SHERB_NOSOUND
    assert shell32.SHEmptyRecycleBinW.call_args_list == [
        call(None, "C:\\", flags),
        call(None, "D:\\", flags),
    ]


def test_recycle_bin_dry_run_only_queries_each_drive(monkeypatch):
    shell32 = Mock()

    def query_drive(_root, info_pointer):
        info_pointer._obj.i64Size = 100
        return 0

    shell32.SHQueryRecycleBinW.side_effect = query_drive
    cleaner = RecycleBinCleaner(dry_run=True)
    monkeypatch.setattr(cleaner, "_shell32", lambda: shell32)
    monkeypatch.setattr(cleaner, "get_local_drive_roots", lambda: ["C:\\", "D:\\"])

    assert cleaner.clear_recycle_bin() == 200
    shell32.SHEmptyRecycleBinW.assert_not_called()


def test_recycle_bin_continues_after_per_drive_failures(monkeypatch):
    shell32 = Mock()
    status_mock = Mock()

    def query_drive(root, info_pointer):
        if root == "E:\\":
            return -0x7FFF0001
        info_pointer._obj.i64Size = 4096 if root == "C:\\" else 2048
        info_pointer._obj.i64NumItems = 1
        return 0

    shell32.SHQueryRecycleBinW.side_effect = query_drive
    shell32.SHEmptyRecycleBinW.side_effect = (0, -0x7FFF0001)
    cleaner = RecycleBinCleaner()
    monkeypatch.setattr(cleaner, "_shell32", lambda: shell32)
    monkeypatch.setattr(
        cleaner, "get_local_drive_roots", lambda: ["C:\\", "D:\\", "E:\\"]
    )
    monkeypatch.setattr(
        "src.cleanup.windows.get_free_bytes",
        Mock(side_effect=[500_000, 504_096, 900_000]),
    )
    monkeypatch.setattr(cleaner, "print_status", status_mock)

    assert cleaner.clear_recycle_bin() == 4096
    messages = [call.args[0] for call in status_mock.call_args_list]
    assert any("D:\\" in message and "0x8000FFFF" in message for message in messages)
    assert any("E:\\" in message and "0x8000FFFF" in message for message in messages)


def test_recycle_bin_raises_when_no_drive_can_be_inspected(monkeypatch):
    shell32 = Mock()
    shell32.SHQueryRecycleBinW.return_value = -0x7FFF0001
    cleaner = RecycleBinCleaner()
    monkeypatch.setattr(cleaner, "_shell32", lambda: shell32)
    monkeypatch.setattr(cleaner, "get_local_drive_roots", lambda: ["C:\\"])
    monkeypatch.setattr(cleaner, "print_status", Mock())

    with pytest.raises(OSError, match="No local Recycle Bins"):
        cleaner.clear_recycle_bin()


def test_native_api_accessors_return_windll_modules():
    assert RecycleBinCleaner._shell32() is not None
    assert RecycleBinCleaner._kernel32() is not None
