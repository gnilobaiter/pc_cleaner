import _winapi
import os
import stat
import sys
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import nullcontext
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.cleanup.filesystem import IO_REPARSE_TAG_AF_UNIX, FolderCleaner
from src.windows_fs import DirectoryEntry, remove_object


def test_clear_folder_deletes_contents_and_returns_size(tmp_path, monkeypatch):
    root = tmp_path / "cache"
    root.mkdir()
    (root / "file.bin").write_bytes(b"abc")
    nested = root / "nested"
    nested.mkdir()
    (nested / "item.bin").write_bytes(b"12345")
    cleaner = FolderCleaner()
    monkeypatch.setattr(
        "src.cleanup.filesystem.get_free_bytes",
        Mock(side_effect=[1_000_000, 1_000_008]),
    )

    deleted = cleaner.clear_folder(root, "Cache")

    assert deleted == 8
    assert list(root.iterdir()) == []


def test_clear_folder_dry_run_preserves_contents(tmp_path, monkeypatch):
    file_path = tmp_path / "file.bin"
    file_path.write_bytes(b"abc")

    deleted = FolderCleaner(dry_run=True).clear_folder(tmp_path, "Cache")

    assert deleted == 3
    assert file_path.exists()


def test_clear_folder_falls_back_to_estimate_when_free_space_probe_fails_before(
    tmp_path, monkeypatch
):
    root = tmp_path / "cache"
    root.mkdir()
    (root / "file.bin").write_bytes(b"abc")
    cleaner = FolderCleaner()
    monkeypatch.setattr(
        "src.cleanup.filesystem.get_free_bytes", Mock(side_effect=OSError("busy"))
    )

    deleted = cleaner.clear_folder(root, "Cache")

    assert deleted == 3
    assert list(root.iterdir()) == []


def test_clear_folder_falls_back_to_estimate_when_free_space_probe_fails_after(
    tmp_path, monkeypatch
):
    root = tmp_path / "cache"
    root.mkdir()
    (root / "file.bin").write_bytes(b"abcde")
    cleaner = FolderCleaner()
    monkeypatch.setattr(
        "src.cleanup.filesystem.get_free_bytes",
        Mock(side_effect=[1_000_000, OSError("busy")]),
    )

    deleted = cleaner.clear_folder(root, "Cache")

    assert deleted == 5
    assert list(root.iterdir()) == []


def test_dry_run_clear_folder_counts_directory_size(tmp_path, monkeypatch):
    nested = tmp_path / "nested"
    nested.mkdir()
    (nested / "data.bin").write_bytes(b"x" * 50)
    remove = Mock()
    monkeypatch.setattr("src.cleanup.filesystem.remove_object", remove)

    assert FolderCleaner(dry_run=True).clear_folder(tmp_path, "Cache") == 50
    remove.assert_not_called()


def test_dry_run_clear_folder_counts_reparse_point_size(monkeypatch):
    entry = DirectoryEntry("socket", stat.FILE_ATTRIBUTE_REPARSE_POINT, 7)
    monkeypatch.setattr(
        "src.cleanup.filesystem.open_relative", lambda *_: nullcontext(1)
    )
    monkeypatch.setattr(
        "src.cleanup.filesystem.get_attributes",
        lambda _: SimpleNamespace(
            attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT, tag=IO_REPARSE_TAG_AF_UNIX
        ),
    )
    remove = Mock()
    monkeypatch.setattr("src.cleanup.filesystem.remove_object", remove)

    assert FolderCleaner(dry_run=True)._estimate_reparse_file(1, entry) == 7
    remove.assert_not_called()


def test_dry_run_clear_folder_ignores_reparse_open_failure(monkeypatch):
    entry = DirectoryEntry("socket", stat.FILE_ATTRIBUTE_REPARSE_POINT, 7)
    monkeypatch.setattr(
        "src.cleanup.filesystem.open_relative", Mock(side_effect=OSError("gone"))
    )

    assert FolderCleaner(dry_run=True)._estimate_reparse_file(1, entry) == 0


def test_dry_run_clear_folder_ignores_permission_errors_and_reports_other_errors(
    tmp_path, monkeypatch
):
    entries = [
        DirectoryEntry(name, stat.FILE_ATTRIBUTE_REPARSE_POINT, 10)
        for name in ("denied", "broken")
    ]
    cleaner = FolderCleaner(dry_run=True)
    status = Mock()
    monkeypatch.setattr(
        "src.cleanup.filesystem.list_directory", Mock(return_value=entries)
    )
    monkeypatch.setattr(
        "src.cleanup.filesystem.open_relative",
        Mock(side_effect=[PermissionError("denied"), RuntimeError("broken")]),
    )
    monkeypatch.setattr(cleaner, "print_status", status)

    assert cleaner.clear_folder(tmp_path, "Cache") == 0
    assert any("Error processing" in call.args[0] for call in status.call_args_list)


def test_dry_run_clear_folder_reports_directory_listing_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "src.cleanup.filesystem.list_directory", Mock(side_effect=OSError("broken"))
    )

    with pytest.raises(OSError, match="broken"):
        FolderCleaner(dry_run=True).clear_folder(tmp_path, "Cache")


def test_clear_folder_skips_inaccessible_or_missing_folder(tmp_path, monkeypatch):
    cleaner = FolderCleaner()
    assert cleaner.clear_folder(tmp_path / "missing", "Cache") == 0
    monkeypatch.setattr(
        "src.cleanup.filesystem.hold_path", Mock(side_effect=PermissionError("denied"))
    )
    with pytest.raises(PermissionError):
        cleaner.clear_folder(tmp_path, "Cache")


def test_dry_run_ignores_disappearing_reparse_file(tmp_path, monkeypatch):
    entry = DirectoryEntry("gone", stat.FILE_ATTRIBUTE_REPARSE_POINT, 10)
    monkeypatch.setattr(
        "src.cleanup.filesystem.list_directory", Mock(return_value=[entry])
    )

    assert FolderCleaner(dry_run=True).clear_folder(tmp_path, "Cache") == 0


def test_safe_af_unix_reparse_point_is_unlinked_without_following_target(
    tmp_path, monkeypatch
):
    path = tmp_path / "socket"
    path.write_bytes(b"socket")
    from src import windows_fs

    original = windows_fs.get_attributes

    def attributes(handle):
        info = original(handle)
        if not info.attributes & stat.FILE_ATTRIBUTE_DIRECTORY:
            info.attributes |= stat.FILE_ATTRIBUTE_REPARSE_POINT
            info.tag = IO_REPARSE_TAG_AF_UNIX
        return info

    monkeypatch.setattr(windows_fs, "get_attributes", attributes)

    assert FolderCleaner()._remove_file(path) is True
    assert not path.exists()


def test_directory_junction_is_quietly_left_in_place(tmp_path):
    root = tmp_path / "cache"
    root.mkdir()
    target = tmp_path / "outside"
    target.mkdir()
    _winapi.CreateJunction(str(target), str(root / "junction"))

    assert FolderCleaner()._remove_tree(root) == (False, 0)
    assert (root / "junction").exists()


def test_clear_folder_does_not_log_unsupported_reparse_points(tmp_path, monkeypatch):
    folder = tmp_path / "cache"
    folder.mkdir()
    target = tmp_path / "outside"
    target.mkdir()
    sentinel = target / "keep.txt"
    sentinel.write_bytes(b"keep")
    junction = folder / "junction"
    _winapi.CreateJunction(str(target), str(junction))
    cleaner = FolderCleaner()
    status_mock = Mock()
    monkeypatch.setattr("src.cleanup.filesystem.get_free_bytes", Mock(return_value=0))
    monkeypatch.setattr(cleaner, "print_status", status_mock)

    assert cleaner.clear_folder(folder, "Cache") == 0
    status_mock.assert_not_called()
    assert junction.exists()
    assert sentinel.read_bytes() == b"keep"


def test_clear_folder_counts_removed_safe_reparse_point(tmp_path, monkeypatch):
    entry = DirectoryEntry("socket", stat.FILE_ATTRIBUTE_REPARSE_POINT, 23)
    cleaner = FolderCleaner()
    monkeypatch.setattr(
        "src.cleanup.filesystem.list_directory", Mock(return_value=[entry])
    )
    remove = Mock(return_value=True)
    monkeypatch.setattr("src.cleanup.filesystem.remove_object", remove)
    monkeypatch.setattr(
        "src.cleanup.filesystem.get_free_bytes", Mock(side_effect=OSError("no volume"))
    )

    assert cleaner.clear_folder(tmp_path, "Cache") == 23
    assert remove.call_args.args[0] == "socket"
    assert isinstance(remove.call_args.kwargs["parent"], int)


def test_clear_folder_ignores_permission_errors_and_reports_other_errors(
    tmp_path, monkeypatch
):
    entries = [DirectoryEntry(name, 0, 10) for name in ("denied", "broken")]
    cleaner = FolderCleaner()
    status = Mock()
    monkeypatch.setattr(
        "src.cleanup.filesystem.list_directory", Mock(return_value=entries)
    )
    monkeypatch.setattr(
        "src.cleanup.filesystem.remove_object",
        Mock(side_effect=[PermissionError("denied"), RuntimeError("broken")]),
    )
    monkeypatch.setattr("src.cleanup.filesystem.get_free_bytes", Mock(return_value=0))
    monkeypatch.setattr(cleaner, "print_status", status)

    assert cleaner.clear_folder(tmp_path, "Cache") == 0
    assert any("Error processing" in call.args[0] for call in status.call_args_list)
    assert cleaner._skipped_items == 1


def test_clear_folder_reports_directory_listing_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "src.cleanup.filesystem.list_directory", Mock(side_effect=OSError("broken"))
    )

    with pytest.raises(OSError, match="broken"):
        FolderCleaner().clear_folder(tmp_path, "Cache")


def test_clear_folder_rechecks_directory_before_recursive_delete(tmp_path, monkeypatch):
    folder = tmp_path / "cache"
    folder.mkdir()
    target = tmp_path / "outside"
    target.mkdir()
    sentinel = target / "keep.txt"
    sentinel.write_bytes(b"keep")
    _winapi.CreateJunction(str(target), str(folder / "junction"))
    entry = DirectoryEntry("junction", stat.FILE_ATTRIBUTE_DIRECTORY, 0)
    scan = Mock(return_value=[entry])
    monkeypatch.setattr("src.cleanup.filesystem.list_directory", scan)

    assert FolderCleaner().clear_folder(folder, "Cache") == 0
    assert scan.call_count == 1
    assert sentinel.read_bytes() == b"keep"


def test_remove_safe_reparse_point_ignores_missing_file(tmp_path):
    assert FolderCleaner()._remove_file(tmp_path / "gone") is None


def test_remove_tree_continues_past_locked_files_and_keeps_their_parents(
    tmp_path, monkeypatch
):
    root = tmp_path / "temp"
    nested = root / "nested"
    nested.mkdir(parents=True)
    locked = nested / "locked.tmp"
    locked.write_bytes(b"1")
    (nested / "free.tmp").write_bytes(b"2")
    (root / "other.tmp").write_bytes(b"3")
    cleaner = FolderCleaner()
    original_remove = remove_object

    def remove(path, *args, **kwargs):
        if os.path.basename(path) == "locked.tmp":
            raise PermissionError("in use")
        return original_remove(path, *args, **kwargs)

    monkeypatch.setattr("src.cleanup.filesystem.remove_object", remove)

    assert cleaner._remove_tree(root) == (False, 2)
    assert sorted(path.name for path in root.rglob("*")) == [
        "locked.tmp",
        "nested",
    ]
    assert cleaner._skipped_items == 1


def test_remove_file_clears_read_only_attribute(tmp_path):
    path = tmp_path / "readonly.tmp"
    path.write_bytes(b"1")
    os.chmod(path, stat.S_IREAD)
    cleaner = FolderCleaner()

    assert cleaner._remove_file(path) is True
    assert not path.exists()


def test_clear_folder_removes_read_only_files_inside_subdirectories(
    tmp_path, monkeypatch
):
    root = tmp_path / "cache"
    nested = root / "nested"
    nested.mkdir(parents=True)
    readonly = nested / "readonly.tmp"
    readonly.write_bytes(b"123")
    os.chmod(readonly, stat.S_IREAD)
    cleaner = FolderCleaner()
    monkeypatch.setattr(
        "src.cleanup.filesystem.get_free_bytes", Mock(side_effect=OSError("n/a"))
    )

    assert cleaner.clear_folder(root, "Cache") == 3
    assert list(root.iterdir()) == []


def test_parallel_cleanup_preserves_locked_files_and_junction_targets(
    tmp_path, monkeypatch
):
    root = tmp_path / "cache"
    nested = root / "nested"
    nested.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    sentinel = outside / "keep.txt"
    sentinel.write_bytes(b"keep")
    for index in range(16):
        branch = nested / str(index)
        branch.mkdir()
        (branch / "free.tmp").write_bytes(b"123")
        (branch / "locked.tmp").write_bytes(b"locked")
    junction = nested / "0" / "junction"
    _winapi.CreateJunction(str(outside), str(junction))
    original_remove = remove_object

    def remove(path, *args, **kwargs):
        if os.path.basename(path) == "locked.tmp":
            raise PermissionError("in use")
        return original_remove(path, *args, **kwargs)

    monkeypatch.setattr("src.cleanup.filesystem.remove_object", remove)
    cleaner = FolderCleaner()
    monkeypatch.setattr(
        "src.cleanup.filesystem.get_free_bytes", Mock(side_effect=OSError("n/a"))
    )

    assert cleaner.clear_folder(root, "Cache") == 16 * 3
    assert cleaner._skipped_items == 16
    assert len(list(nested.glob("*/locked.tmp"))) == 16
    assert not list(nested.glob("*/free.tmp"))
    assert junction.exists()
    assert sentinel.read_bytes() == b"keep"


def test_remove_file_reports_unremovable_file(tmp_path, monkeypatch):
    path = tmp_path / "locked.tmp"
    path.write_bytes(b"1")
    monkeypatch.setattr(
        "src.cleanup.filesystem.remove_object",
        Mock(side_effect=PermissionError("locked")),
    )
    cleaner = FolderCleaner()

    assert cleaner._remove_file(path) is False
    assert cleaner._skipped_items == 1


def test_remove_file_distinguishes_vanished_file_from_removed(tmp_path):
    cleaner = FolderCleaner()

    assert cleaner._remove_file(tmp_path / "missing.tmp") is None
    assert cleaner._skipped_items == 0


def test_remove_file_preserves_readonly_attribute_on_external_hardlink(tmp_path):
    outside = tmp_path / "outside"
    outside.write_bytes(b"keep")
    cache = tmp_path / "cache"
    cache.mkdir()
    link = cache / "link.tmp"
    os.link(outside, link)
    os.chmod(outside, stat.S_IREAD)
    try:
        assert FolderCleaner()._remove_file(link) is True
        assert not link.exists()
        assert outside.read_bytes() == b"keep"
        assert outside.stat().st_file_attributes & stat.FILE_ATTRIBUTE_READONLY
    finally:
        os.chmod(outside, stat.S_IWRITE)


def test_remove_tree_reports_unreadable_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "src.cleanup.filesystem.list_directory", Mock(side_effect=OSError("denied"))
    )
    cleaner = FolderCleaner()

    assert cleaner._remove_tree(tmp_path) == (False, 0)
    assert cleaner._skipped_items == 1


def test_remove_tree_keeps_directory_with_unsafe_reparse_child(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    target = tmp_path / "outside"
    target.mkdir()
    _winapi.CreateJunction(str(target), str(root / "junction"))

    assert FolderCleaner()._remove_tree(root) == (False, 0)
    assert (root / "junction").exists()


def test_remove_tree_reports_directory_that_cannot_be_removed(tmp_path, monkeypatch):
    root = tmp_path / "root"
    root.mkdir()
    monkeypatch.setattr(
        "src.cleanup.filesystem.remove_object", Mock(side_effect=OSError("in use"))
    )
    cleaner = FolderCleaner()

    assert cleaner._remove_tree(root) == (False, 0)
    assert cleaner._skipped_items == 1


def test_remove_tree_removes_read_only_directory(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    os.chmod(root, stat.S_IREAD)

    assert FolderCleaner()._remove_tree(root) == (True, 0)
    assert not root.exists()


def test_clear_folder_reports_skipped_items(tmp_path, monkeypatch):
    (tmp_path / "locked.tmp").write_bytes(b"1")
    cleaner = FolderCleaner()
    status = Mock()
    monkeypatch.setattr(cleaner, "print_status", status)
    monkeypatch.setattr(
        "src.cleanup.filesystem.remove_object",
        Mock(side_effect=PermissionError("locked")),
    )
    monkeypatch.setattr(
        "src.cleanup.filesystem.get_free_bytes", Mock(side_effect=[0, 1000])
    )

    assert cleaner.clear_folder(tmp_path, "Cache") == 0
    assert "Skipped 1 item(s)" in status.call_args.args[0]


def test_parallel_cleanup_stops_workers_on_interrupt(tmp_path, monkeypatch):
    for index in range(32):
        (tmp_path / f"{index}.tmp").write_bytes(b"abc")
    cleaner = FolderCleaner()
    started = Event()
    calls = Mock()

    def remove(path, **_kwargs):
        calls(path)
        started.set()
        assert cleaner._cancelled.wait(5)
        return False

    def interrupt(futures, timeout):
        assert timeout == 0.1
        if not cleaner._cancelled.is_set():
            assert started.wait(5)
            raise KeyboardInterrupt
        return wait(futures, timeout=timeout)

    monkeypatch.setattr("src.cleanup.filesystem.remove_object", remove)
    monkeypatch.setattr("src.cleanup.filesystem.wait", interrupt)
    with pytest.raises(KeyboardInterrupt):
        cleaner.clear_folder(tmp_path, "Cache")

    assert 1 <= calls.call_count <= 8
    assert len(list(tmp_path.iterdir())) == 32


def test_parallel_cleanup_waits_for_active_workers_on_submit_failure(
    tmp_path, monkeypatch
):
    nested = tmp_path / "nested"
    nested.mkdir()
    for index in range(32):
        (nested / f"{index}.tmp").write_bytes(b"abc")
    cleaner = FolderCleaner()
    started = Event()
    finished = Event()
    submit = ThreadPoolExecutor.submit

    def remove(_path, **_kwargs):
        started.set()
        assert cleaner._cancelled.wait(5)
        with pytest.raises(OSError):
            nested.rename(tmp_path / "renamed")
        finished.set()
        return False

    def failing_submit(executor, fn, *args, **kwargs):
        if started.is_set():
            raise RuntimeError("could not submit")
        future = submit(executor, fn, *args, **kwargs)
        assert started.wait(5)
        return future

    monkeypatch.setattr("src.cleanup.filesystem.remove_object", remove)
    monkeypatch.setattr(ThreadPoolExecutor, "submit", failing_submit)

    assert cleaner.clear_folder(tmp_path, "Cache") == 0
    assert finished.is_set()
    assert len(list(nested.iterdir())) == 32


def test_dry_run_does_not_count_files_behind_nested_junction(tmp_path):
    root = tmp_path / "cache"
    nested = root / "nested"
    nested.mkdir(parents=True)
    (nested / "free.tmp").write_bytes(b"abc")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_bytes(b"outside")
    _winapi.CreateJunction(str(outside), str(nested / "junction"))

    assert FolderCleaner(dry_run=True).clear_folder(root, "Cache") == 3
    assert (nested / "free.tmp").exists()
    assert (outside / "keep.txt").read_bytes() == b"outside"


def test_clear_folder_preserves_active_pyinstaller_bundle(tmp_path, monkeypatch):
    bundle = tmp_path / "_MEI12345"
    bundle.mkdir()
    (bundle / "keep.dll").write_bytes(b"keep")
    (tmp_path / "free.tmp").write_bytes(b"abc")
    monkeypatch.setattr(sys, "_MEIPASS", str(bundle), raising=False)
    monkeypatch.setattr(
        "src.cleanup.filesystem.get_free_bytes", Mock(side_effect=OSError("n/a"))
    )

    assert FolderCleaner().clear_folder(tmp_path, "Cache") == 3
    assert FolderCleaner().clear_folder(bundle, "Cache") == 0
    assert (bundle / "keep.dll").read_bytes() == b"keep"
    assert not (tmp_path / "free.tmp").exists()


def test_clear_folder_preserves_active_bundle_referenced_through_junction(
    tmp_path, monkeypatch
):
    root = tmp_path / "cache"
    bundle = root / "_MEI12345"
    bundle.mkdir(parents=True)
    (bundle / "keep.dll").write_bytes(b"keep")
    (root / "free.tmp").write_bytes(b"abc")
    alias = tmp_path / "alias"
    _winapi.CreateJunction(str(root), str(alias))
    monkeypatch.setattr(sys, "_MEIPASS", str(alias / bundle.name), raising=False)
    monkeypatch.setattr(
        "src.cleanup.filesystem.get_free_bytes", Mock(side_effect=OSError("n/a"))
    )

    assert FolderCleaner().clear_folder(root, "Cache") == 3
    assert FolderCleaner().clear_folder(bundle, "Cache") == 0
    assert (bundle / "keep.dll").read_bytes() == b"keep"
    assert not (root / "free.tmp").exists()


def test_fallback_does_not_count_file_that_disappeared_before_deletion(
    tmp_path, monkeypatch
):
    entry = DirectoryEntry("gone", 0, 123)
    monkeypatch.setattr(
        "src.cleanup.filesystem.list_directory", Mock(return_value=[entry])
    )
    monkeypatch.setattr(
        "src.cleanup.filesystem.get_free_bytes", Mock(side_effect=OSError("n/a"))
    )

    assert FolderCleaner().clear_folder(tmp_path, "Cache") == 0


def test_directory_symlink_is_preserved(tmp_path, monkeypatch):
    entry = DirectoryEntry(
        "link", stat.FILE_ATTRIBUTE_DIRECTORY | stat.FILE_ATTRIBUTE_REPARSE_POINT, 0
    )
    monkeypatch.setattr(
        "src.cleanup.filesystem.list_directory", Mock(return_value=[entry])
    )
    remove = Mock()
    monkeypatch.setattr("src.cleanup.filesystem.remove_object", remove)

    assert FolderCleaner().clear_folder(tmp_path, "Cache") == 0
    remove.assert_not_called()
