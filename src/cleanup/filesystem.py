from __future__ import annotations

import os
import stat
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import nullcontext
from pathlib import Path
from threading import Event, Lock
from typing import Callable, Optional

from src.cleanup.windows import get_free_bytes
from src.paths import get_active_bundle_path, is_trusted_cleanup_path
from src.utils import print_status
from src.windows_fs import (
    FILE_READ_ATTRIBUTES,
    IO_REPARSE_TAG_AF_UNIX,
    IO_REPARSE_TAG_SYMLINK,
    DirectoryEntry,
    get_attributes,
    hold_directory,
    hold_path,
    list_directory,
    open_relative,
    remove_object,
)

DELETE_WORKERS = 8
DELETE_BATCH_SIZE = 128


class FolderCleaner:
    def __init__(
        self, dry_run: bool = False, status: Callable[..., None] = print_status
    ):
        self.dry_run = dry_run
        self.print_status = status
        self._skipped_items = 0
        self._skip_lock = Lock()
        self._cancelled = Event()
        self._bundle_path: Optional[str] = None

    def clear_folder(self, folder: Path, name: str) -> int:
        if not is_trusted_cleanup_path(str(folder), name):
            return 0
        self._skipped_items = 0
        self._cancelled.clear()
        try:
            with hold_path(folder) as handle:
                folder = Path(os.path.realpath(folder))
                self._bundle_path = get_active_bundle_path()
                free_before = None
                if not self.dry_run:
                    try:
                        free_before = get_free_bytes(folder.anchor)
                    except OSError:
                        pass
                with ThreadPoolExecutor(max_workers=DELETE_WORKERS) as executor:
                    _, fallback_size = self._remove_tree(
                        folder, executor=executor, keep_root=True, handle=handle
                    )
                if self._skipped_items:
                    self.print_status(
                        f"Skipped {self._skipped_items} item(s) in use or protected in {folder}",
                        emoji="[💽]",
                    )
                if not fallback_size or free_before is None:
                    return fallback_size
                try:
                    return max(0, get_free_bytes(folder.anchor) - free_before)
                except OSError:
                    return fallback_size
        except FileNotFoundError:
            return 0

    def _record_skipped_item(self) -> None:
        with self._skip_lock:
            self._skipped_items += 1

    def _remove_file(
        self, path: Path | str, parent: Optional[int] = None
    ) -> Optional[bool]:
        if self._cancelled.is_set():
            return False
        try:
            if remove_object(path, parent=parent):
                return True
        except FileNotFoundError:
            return None
        except OSError:
            pass
        self._record_skipped_item()
        return False

    def _estimate_reparse_file(self, parent: int, entry: DirectoryEntry) -> int:
        try:
            with open_relative(parent, entry.name, FILE_READ_ATTRIBUTES) as handle:
                info = get_attributes(handle)
                if info.attributes & stat.FILE_ATTRIBUTE_DIRECTORY:
                    return 0
                if info.tag in {IO_REPARSE_TAG_AF_UNIX, IO_REPARSE_TAG_SYMLINK}:
                    return entry.size
        except OSError:
            pass
        return 0

    def _remove_entries(
        self,
        directory: Path,
        handle: int,
        entries: list[DirectoryEntry],
        executor: Optional[ThreadPoolExecutor] = None,
    ) -> tuple[bool, int]:
        complete = True
        size = 0
        for entry in entries:
            if self._cancelled.is_set():
                return False, size
            try:
                reparse = entry.attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
                if entry.attributes & stat.FILE_ATTRIBUTE_DIRECTORY:
                    child = directory / entry.name
                    if (
                        self._bundle_path
                        and os.path.normcase(str(child)) == self._bundle_path
                    ):
                        complete = False
                        continue
                    if reparse:
                        complete = False
                        continue
                    removed, removed_size = self._remove_tree(
                        child, parent=handle, executor=executor
                    )
                    complete = removed and complete
                    size += removed_size
                elif self.dry_run:
                    size += (
                        self._estimate_reparse_file(handle, entry)
                        if reparse
                        else entry.size
                    )
                else:
                    removed = self._remove_file(entry.name, handle)
                    if removed:
                        size += entry.size
                    elif removed is False:
                        complete = False
            except FileNotFoundError:
                continue
            except PermissionError:
                self._record_skipped_item()
                complete = False
            except Exception as error:  # noqa: BLE001
                complete = False
                self.print_status(
                    f"Error processing {directory / entry.name}: {error}",
                    error=True,
                    emoji="[❗]",
                )
        return complete, size

    def _parallel_entries(
        self,
        directory: Path,
        handle: int,
        children: list[DirectoryEntry],
        executor: ThreadPoolExecutor,
    ) -> tuple[bool, int]:
        batch_size = min(
            DELETE_BATCH_SIZE,
            (len(children) + DELETE_WORKERS - 1) // DELETE_WORKERS,
        )
        futures = []
        complete = True
        size = 0
        try:
            for index in range(0, len(children), batch_size):
                futures.append(
                    executor.submit(
                        self._remove_entries,
                        directory,
                        handle,
                        children[index : index + batch_size],
                    )
                )
            for future in futures:
                while not future.done():
                    wait((future,), timeout=0.1)
                removed, removed_size = future.result()
                complete = removed and complete
                size += removed_size
        except BaseException:
            self._cancelled.set()
            while True:
                try:
                    _, pending = wait(futures, timeout=0.1)
                    if pending:
                        continue
                    executor.shutdown(wait=True)
                    break
                except KeyboardInterrupt:
                    continue
            raise
        return complete, size

    def _remove_tree(
        self,
        directory: Path,
        *,
        executor: Optional[ThreadPoolExecutor] = None,
        keep_root: bool = False,
        handle: Optional[int] = None,
        parent: Optional[int] = None,
    ) -> tuple[bool, int]:
        if self._cancelled.is_set():
            return False, 0
        try:
            context = (
                nullcontext(handle)
                if handle is not None
                else (
                    hold_path(directory)
                    if parent is None
                    else hold_directory(directory, parent)
                )
            )
            with context as directory_handle:
                children = list_directory(directory_handle)
                if executor is not None and len(children) >= DELETE_WORKERS:
                    complete, size = self._parallel_entries(
                        directory, directory_handle, children, executor
                    )
                else:
                    complete, size = self._remove_entries(
                        directory, directory_handle, children, executor
                    )
        except FileNotFoundError:
            return True, 0
        except OSError:
            if keep_root:
                raise
            self._record_skipped_item()
            return False, 0

        if keep_root or self.dry_run or not complete:
            return complete, size
        if self._cancelled.is_set():
            return False, size
        try:
            if remove_object(directory, directory=True, parent=parent):
                return True, size
        except FileNotFoundError:
            return True, size
        except OSError:
            pass
        self._record_skipped_item()
        return False, size
