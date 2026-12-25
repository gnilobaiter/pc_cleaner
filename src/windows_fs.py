from __future__ import annotations

import ctypes
import os
import stat
import struct
from collections.abc import Generator
from contextlib import ExitStack, contextmanager
from ctypes import wintypes
from pathlib import Path
from typing import NamedTuple, Optional

from src.windows_native import (
    DELETE,
    ERROR_NO_MORE_FILES,
    FILE_ATTRIBUTE_TAG_INFO_CLASS,
    FILE_CREATE,
    FILE_DIRECTORY_FILE,
    FILE_DISPOSITION_DELETE,
    FILE_DISPOSITION_IGNORE_READONLY_ATTRIBUTE,
    FILE_DISPOSITION_INFO_CLASS,
    FILE_DISPOSITION_INFO_EX_CLASS,
    FILE_FLAG_BACKUP_SEMANTICS,
    FILE_FLAG_OPEN_REPARSE_POINT,
    FILE_FULL_DIRECTORY_INFO_CLASS,
    FILE_FULL_DIRECTORY_RESTART_INFO_CLASS,
    FILE_LIST_DIRECTORY,
    FILE_OPEN,
    FILE_OPEN_IF,
    FILE_OPEN_REPARSE_POINT,
    FILE_READ_ATTRIBUTES,
    FILE_RENAME_INFORMATION,
    FILE_SHARE_READ,
    FILE_STANDARD_INFO_CLASS,
    FILE_SYNCHRONOUS_IO_NONALERT,
    GENERIC_READ,
    GENERIC_WRITE,
    INVALID_HANDLE_VALUE,
    IO_REPARSE_TAG_AF_UNIX,
    IO_REPARSE_TAG_SYMLINK,
    OBJ_CASE_INSENSITIVE,
    OPEN_EXISTING,
    SYNCHRONIZE,
    FileAttributeTagInfo,
    FileRenameInfo,
    FileStandardInfo,
    IoStatusBlock,
    ObjectAttributes,
    UnicodeString,
    _close_handle,
    _create_file,
    _create_relative,
    _get_info,
    _read_file,
    _rename_file,
    _set_info,
    _status_to_error,
    _write_file,
)


class DirectoryEntry(NamedTuple):
    name: str
    attributes: int
    size: int


_DIRECTORY_HEADER = struct.Struct("<IIqqqqqqIII")


def _validate_name(name: str) -> None:
    if not name or name in {".", ".."} or any(char in name for char in "\\/:\x00"):
        raise ValueError(f"Invalid relative file name: {name}")


@contextmanager
def open_relative(
    parent: int,
    name: str,
    access: int,
    *,
    disposition: int = FILE_OPEN,
    directory: bool = False,
) -> Generator[int, None, None]:
    _validate_name(name)
    encoded_name = name.encode("utf-16-le", errors="surrogatepass")
    name_buffer = ctypes.create_string_buffer(encoded_name, len(encoded_name) + 2)
    name_length = len(encoded_name)
    unicode_name = UnicodeString(
        name_length, name_length + 2, ctypes.cast(name_buffer, wintypes.LPWSTR)
    )
    attributes = ObjectAttributes(
        ctypes.sizeof(ObjectAttributes),
        parent,
        ctypes.pointer(unicode_name),
        OBJ_CASE_INSENSITIVE,
        None,
        None,
    )
    status = IoStatusBlock()
    handle = wintypes.HANDLE()
    options = FILE_OPEN_REPARSE_POINT | FILE_SYNCHRONOUS_IO_NONALERT
    if directory:
        options |= FILE_DIRECTORY_FILE
    result = _create_relative(
        ctypes.byref(handle),
        access | SYNCHRONIZE,
        ctypes.byref(attributes),
        ctypes.byref(status),
        None,
        stat.FILE_ATTRIBUTE_NORMAL,
        FILE_SHARE_READ,
        disposition,
        options,
        None,
        0,
    )
    if result < 0:
        raise ctypes.WinError(_status_to_error(result))
    try:
        yield handle.value
    finally:
        _close_handle(handle)


def list_directory(handle: int) -> list[DirectoryEntry]:
    buffer = ctypes.create_string_buffer(64 * 1024)
    info_class = FILE_FULL_DIRECTORY_RESTART_INFO_CLASS
    entries = []
    while True:
        if not _get_info(handle, info_class, buffer, len(buffer)):
            error = ctypes.get_last_error()
            if error == ERROR_NO_MORE_FILES:
                return entries
            raise ctypes.WinError(error)
        info_class = FILE_FULL_DIRECTORY_INFO_CLASS
        offset = 0
        while True:
            next_offset, _, _, _, _, _, size, _, attributes, name_length, _ = (
                _DIRECTORY_HEADER.unpack_from(buffer, offset)
            )
            start = offset + _DIRECTORY_HEADER.size
            name = buffer[start : start + name_length].decode(
                "utf-16-le", errors="surrogatepass"
            )
            if name not in {".", ".."}:
                entries.append(DirectoryEntry(name, attributes, size))
            if not next_offset:
                break
            offset += next_offset


@contextmanager
def open_object(path: Path | str, access: int) -> Generator[int, None, None]:
    handle = _create_file(
        str(path),
        access,
        FILE_SHARE_READ,
        None,
        OPEN_EXISTING,
        FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT,
        None,
    )
    if handle == INVALID_HANDLE_VALUE:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield handle
    finally:
        _close_handle(handle)


def get_attributes(handle: int) -> FileAttributeTagInfo:
    info = FileAttributeTagInfo()
    if not _get_info(
        handle, FILE_ATTRIBUTE_TAG_INFO_CLASS, ctypes.byref(info), ctypes.sizeof(info)
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    return info


def get_standard_info(handle: int) -> FileStandardInfo:
    info = FileStandardInfo()
    if not _get_info(
        handle, FILE_STANDARD_INFO_CLASS, ctypes.byref(info), ctypes.sizeof(info)
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    return info


def read_local_file(path: Path, max_size: int, parent: Optional[int] = None) -> bytes:
    if parent is None:
        with hold_path(path.parent) as parent_handle:
            return read_local_file(path, max_size, parent_handle)
    with open_relative(parent, path.name, GENERIC_READ) as handle:
        info = get_attributes(handle)
        if info.attributes & (
            stat.FILE_ATTRIBUTE_DIRECTORY | stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise PermissionError(f"Unsafe file: {path}")
        standard = get_standard_info(handle)
        if standard.number_of_links != 1 or standard.end_of_file > max_size:
            raise PermissionError(f"Unsafe or oversized file: {path}")
        buffer = ctypes.create_string_buffer(max_size + 1)
        read = wintypes.DWORD()
        if not _read_file(handle, buffer, len(buffer), ctypes.byref(read), None):
            raise ctypes.WinError(ctypes.get_last_error())
        if read.value > max_size:
            raise ValueError(f"Oversized file: {path}")
        return buffer.raw[: read.value]


def replace_handle(handle: int, destination: str, max_size: int) -> None:
    _validate_name(destination)
    info = get_attributes(handle)
    if info.attributes & (
        stat.FILE_ATTRIBUTE_DIRECTORY | stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise PermissionError(f"Unsafe file: {destination}")
    standard = get_standard_info(handle)
    if standard.number_of_links != 1 or standard.end_of_file > max_size:
        raise PermissionError(f"Unsafe or oversized file: {destination}")
    name = destination.encode("utf-16-le")
    buffer = ctypes.create_string_buffer(ctypes.sizeof(FileRenameInfo) + len(name))
    rename = FileRenameInfo.from_buffer(buffer)
    rename.replace = True
    rename.length = len(name)
    ctypes.memmove(
        ctypes.addressof(buffer) + FileRenameInfo.name.offset, name, len(name)
    )
    status = IoStatusBlock()
    result = _rename_file(
        handle, ctypes.byref(status), buffer, len(buffer), FILE_RENAME_INFORMATION
    )
    if result < 0:
        raise ctypes.WinError(_status_to_error(result))


@contextmanager
def hold_directory(
    path: Path, parent: Optional[int] = None, *, create: bool = False
) -> Generator[int, None, None]:
    access = FILE_LIST_DIRECTORY | FILE_READ_ATTRIBUTES
    context = (
        open_object(path, access)
        if parent is None
        else open_relative(
            parent,
            path.name,
            access,
            disposition=FILE_OPEN_IF if create else FILE_OPEN,
            directory=create,
        )
    )
    with context as handle:
        info = get_attributes(handle)
        if not info.attributes & stat.FILE_ATTRIBUTE_DIRECTORY or (
            info.attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise PermissionError(f"Unsafe directory: {path}")
        yield handle


@contextmanager
def hold_path(path: Path, *, create: bool = False) -> Generator[int, None, None]:
    path = Path(os.path.abspath(path))
    with ExitStack() as stack:
        handle = stack.enter_context(hold_directory(Path(path.anchor)))
        for directory in (*reversed(path.parents), path):
            if directory == Path(path.anchor):
                continue
            handle = stack.enter_context(
                hold_directory(directory, handle, create=create)
            )
        yield handle


def remove_object(
    path: Path | str, *, directory: bool = False, parent: Optional[int] = None
) -> bool:
    if parent is None:
        with hold_path(Path(path).parent) as parent_handle:
            return remove_object(path, directory=directory, parent=parent_handle)
    with open_relative(
        parent, os.path.basename(path), DELETE | FILE_READ_ATTRIBUTES
    ) as handle:
        info = get_attributes(handle)
        is_directory = bool(info.attributes & stat.FILE_ATTRIBUTE_DIRECTORY)
        if is_directory != directory:
            return False
        if info.attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT and (
            directory
            or info.tag not in {IO_REPARSE_TAG_AF_UNIX, IO_REPARSE_TAG_SYMLINK}
        ):
            return False
        return _delete_handle(handle, info.attributes)


def _delete_handle(handle: int, attributes: int) -> bool:
    disposition = wintypes.DWORD(
        FILE_DISPOSITION_DELETE | FILE_DISPOSITION_IGNORE_READONLY_ATTRIBUTE
    )
    if _set_info(
        handle,
        FILE_DISPOSITION_INFO_EX_CLASS,
        ctypes.byref(disposition),
        ctypes.sizeof(disposition),
    ):
        return True
    if attributes & stat.FILE_ATTRIBUTE_READONLY:
        raise ctypes.WinError(ctypes.get_last_error())
    delete = ctypes.c_ubyte(1)
    if not _set_info(
        handle,
        FILE_DISPOSITION_INFO_CLASS,
        ctypes.byref(delete),
        ctypes.sizeof(delete),
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    return True


def write_local_file(
    parent: int, name: str, data: bytes, *, replace: Optional[str] = None, max_size: int
) -> None:
    if len(data) > max_size:
        raise ValueError("File exceeds maximum size")
    with open_relative(
        parent,
        name,
        GENERIC_WRITE | DELETE | FILE_READ_ATTRIBUTES,
        disposition=FILE_CREATE,
    ) as handle:
        try:
            written = wintypes.DWORD()
            if not _write_file(handle, data, len(data), ctypes.byref(written), None):
                raise ctypes.WinError(ctypes.get_last_error())
            if written.value != len(data):
                raise OSError("Incomplete file write")
        except BaseException:
            _delete_handle(handle, 0)
            raise
        if replace is not None:
            try:
                replace_handle(handle, replace, max_size)
            except (OSError, ValueError):
                _delete_handle(handle, 0)
                raise
