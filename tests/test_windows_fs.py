import _winapi
import ctypes
import os
import stat
import struct
from ctypes import wintypes
from unittest.mock import Mock

import pytest

from src import windows_fs


def test_hold_path_blocks_ancestor_rename_and_releases_on_error(tmp_path):
    ancestor = tmp_path / "ancestor"
    child = ancestor / "child"
    child.mkdir(parents=True)
    renamed = tmp_path / "renamed"

    with pytest.raises(RuntimeError, match="test"), windows_fs.hold_path(child):
        with pytest.raises(OSError):
            ancestor.rename(renamed)
        raise RuntimeError("test")

    ancestor.rename(renamed)
    assert (renamed / "child").is_dir()


def test_hold_path_and_remove_object_reject_directory_junction(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    sentinel = outside / "keep.txt"
    sentinel.write_bytes(b"outside")
    junction = tmp_path / "junction"
    _winapi.CreateJunction(str(outside), str(junction))

    with pytest.raises(PermissionError), windows_fs.hold_path(junction):
        pytest.fail("junction was opened for traversal")
    assert windows_fs.remove_object(junction, directory=True) is False
    assert windows_fs.remove_object(junction) is False
    assert sentinel.read_bytes() == b"outside"


def test_read_local_file_rejects_external_hardlink(tmp_path):
    original = tmp_path / "original"
    original.write_bytes(b"keep")
    link = tmp_path / "link"
    os.link(original, link)

    with pytest.raises(PermissionError):
        windows_fs.read_local_file(link, 1024)
    assert original.read_bytes() == b"keep"


def test_remove_object_uses_legacy_disposition_when_extended_is_unsupported(
    tmp_path, monkeypatch
):
    target = tmp_path / "file"
    target.write_bytes(b"data")
    original = windows_fs._set_info

    def set_info(handle, info_class, pointer, size):
        if info_class == windows_fs.FILE_DISPOSITION_INFO_EX_CLASS:
            ctypes.set_last_error(87)
            return False
        return original(handle, info_class, pointer, size)

    monkeypatch.setattr(windows_fs, "_set_info", set_info)

    assert windows_fs.remove_object(target) is True
    assert not target.exists()


def test_remove_object_does_not_change_readonly_attribute_on_api_failure(
    tmp_path, monkeypatch
):
    target = tmp_path / "file"
    target.write_bytes(b"data")
    os.chmod(target, stat.S_IREAD)
    set_info = Mock(return_value=False)
    monkeypatch.setattr(windows_fs, "_set_info", set_info)
    try:
        with pytest.raises(OSError):
            windows_fs.remove_object(target)
        assert target.read_bytes() == b"data"
        assert target.stat().st_file_attributes & stat.FILE_ATTRIBUTE_READONLY
        assert set_info.call_count == 1
    finally:
        os.chmod(target, stat.S_IWRITE)


def test_replace_handle_rejects_path_components_and_hardlink(tmp_path):
    source = tmp_path / "source"
    source.write_bytes(b"new")
    another = tmp_path / "another"
    another.mkdir()
    with (
        windows_fs.hold_path(tmp_path) as parent,
        windows_fs.open_relative(parent, source.name, windows_fs.DELETE) as handle,
        pytest.raises(ValueError),
    ):
        windows_fs.replace_handle(handle, "another/destination", 1024)

    link = tmp_path / "link"
    os.link(source, link)
    destination = tmp_path / "destination"
    destination.write_bytes(b"old")
    with (
        windows_fs.hold_path(tmp_path) as parent,
        windows_fs.open_relative(
            parent, link.name, windows_fs.DELETE | windows_fs.FILE_READ_ATTRIBUTES
        ) as handle,
        pytest.raises(PermissionError),
    ):
        windows_fs.replace_handle(handle, destination.name, 1024)
    assert source.read_bytes() == b"new"
    assert destination.read_bytes() == b"old"


def test_replace_local_file_preserves_destination_on_native_failure(
    tmp_path, monkeypatch
):
    source = tmp_path / "source"
    source.write_bytes(b"new")
    destination = tmp_path / "destination"
    destination.write_bytes(b"old")
    monkeypatch.setattr(windows_fs, "_rename_file", Mock(return_value=-1))
    monkeypatch.setattr(windows_fs, "_status_to_error", Mock(return_value=5))

    with (
        windows_fs.hold_path(tmp_path) as parent,
        windows_fs.open_relative(
            parent, source.name, windows_fs.DELETE | windows_fs.FILE_READ_ATTRIBUTES
        ) as handle,
        pytest.raises(OSError),
    ):
        windows_fs.replace_handle(handle, destination.name, 1024)
    assert source.read_bytes() == b"new"
    assert destination.read_bytes() == b"old"


def test_relative_access_refuses_directory_converted_to_junction_while_open(tmp_path):
    directory = tmp_path / "held"
    directory.mkdir()
    target = tmp_path / "target"
    target.mkdir()
    sentinel = target / "sentinel"
    sentinel.write_bytes(b"outside")
    substitute = ("\\??\\" + str(target)).encode("utf-16-le")
    display = str(target).encode("utf-16-le")
    payload = (
        struct.pack("<HHHH", 0, len(substitute), len(substitute) + 2, len(display))
        + substitute
        + b"\x00\x00"
        + display
        + b"\x00\x00"
    )
    content = struct.pack("<IHH", 0xA0000003, len(payload), 0) + payload
    buffer = ctypes.create_string_buffer(content)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel32.CreateFileW
    create.argtypes = windows_fs._create_file.argtypes
    create.restype = wintypes.HANDLE
    control = kernel32.DeviceIoControl
    control.argtypes = (
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        wintypes.LPVOID,
    )
    control.restype = wintypes.BOOL

    with windows_fs.hold_path(directory) as parent:
        metadata = create(str(directory), 0x100, 7, None, 3, 0x02200000, None)
        assert metadata != windows_fs.INVALID_HANDLE_VALUE
        try:
            returned = wintypes.DWORD()
            assert control(
                metadata,
                0x900A4,
                buffer,
                len(content),
                None,
                0,
                ctypes.byref(returned),
                None,
            )
        finally:
            windows_fs._close_handle(metadata)
        with pytest.raises(OSError):
            windows_fs.remove_object(directory / sentinel.name, parent=parent)
        with pytest.raises(OSError):
            windows_fs.write_local_file(parent, "new", b"bad", max_size=1024)
        try:
            entries = windows_fs.list_directory(parent)
        except OSError:
            pass
        else:
            assert sentinel.name not in {entry.name for entry in entries}

    assert sentinel.read_bytes() == b"outside"
    assert not (target / "new").exists()


def test_native_listing_handles_multiple_buffers_and_unicode_names(tmp_path):
    expected = {f"{index}-{'я' * 110}-😀.tmp" for index in range(500)}
    for name in expected:
        (tmp_path / name).write_bytes(b"abc")
    with windows_fs.hold_path(tmp_path) as parent:
        entries = windows_fs.list_directory(parent)
        assert {entry.name for entry in entries} == expected
        assert all(entry.size == 3 for entry in entries)
        assert windows_fs.remove_object(tmp_path / entries[0].name, parent=parent)

    assert len(list(tmp_path.iterdir())) == len(expected) - 1


def test_read_local_file_rejects_directory(tmp_path):
    directory = tmp_path / "directory"
    directory.mkdir()
    with pytest.raises(PermissionError):
        windows_fs.read_local_file(directory, 64)


def test_write_local_file_rejects_oversized_content(tmp_path):
    with windows_fs.hold_path(tmp_path) as parent, pytest.raises(ValueError):
        windows_fs.write_local_file(parent, "file", b"data", max_size=1)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("result", [False, True])
def test_write_local_file_cleans_partial_file_after_failed_write(
    tmp_path, monkeypatch, result
):
    def failed_write(*_args):
        ctypes.set_last_error(112)
        return result

    monkeypatch.setattr(windows_fs, "_write_file", failed_write)
    with windows_fs.hold_path(tmp_path) as parent, pytest.raises(OSError):
        windows_fs.write_local_file(parent, "file.tmp", b"data", max_size=1024)
    assert not list(tmp_path.iterdir())


def test_write_local_file_keeps_published_file_if_rename_is_interrupted(
    tmp_path, monkeypatch
):
    destination = tmp_path / "preset.json"
    destination.write_bytes(b"old")
    rename = windows_fs._rename_file

    def interrupt_after_rename(*args):
        assert rename(*args) == 0
        raise KeyboardInterrupt

    monkeypatch.setattr(windows_fs, "_rename_file", interrupt_after_rename)
    with windows_fs.hold_path(tmp_path) as parent, pytest.raises(KeyboardInterrupt):
        windows_fs.write_local_file(
            parent, "preset.tmp", b"new", replace=destination.name, max_size=1024
        )

    assert destination.read_bytes() == b"new"
    assert not (tmp_path / "preset.tmp").exists()
