import _winapi
from types import SimpleNamespace

import pytest

from src import config, paths
from src.cleanup.filesystem import FolderCleaner


def test_get_temp_dirs_ignores_overridden_environment_roots(monkeypatch, tmp_path):
    variables = {
        "SystemRoot": str(tmp_path / "Windows"),
        "SystemDrive": tmp_path.drive,
        "USERPROFILE": str(tmp_path / "Profile"),
        "LOCALAPPDATA": str(tmp_path / "Local"),
        "APPDATA": str(tmp_path / "Roaming"),
        "PROGRAMDATA": str(tmp_path / "ProgramData"),
    }
    for key in variables:
        monkeypatch.setenv(key, r"D:\untrusted")
    monkeypatch.setenv("TEMP", r"D:\untrusted\Temp")
    monkeypatch.setenv("TMP", r"D:\untrusted\Temp")
    monkeypatch.setattr(config, "get_cleanup_variables", lambda: variables)
    monkeypatch.setattr(paths, "_windows_directory", lambda: variables["SystemRoot"])
    monkeypatch.setattr(
        paths,
        "get_trusted_roots",
        lambda: tuple(variables.values())[2:] + (variables["SystemRoot"],),
    )

    directories = config.get_temp_dirs()
    assert directories
    assert all("untrusted" not in path for _, path, _, _ in directories)
    assert ("System Temp", str(tmp_path / "Windows" / "Temp")) in [
        (name, path) for name, path, _, _ in directories
    ]


def test_get_temp_dirs_has_confirmed_and_unconfirmed_entries():
    directories = config.get_temp_dirs()

    assert any(needs_confirmation for _, _, _, needs_confirmation in directories)
    assert any(not needs_confirmation for _, _, _, needs_confirmation in directories)
    assert len({(name, path) for name, path, _, _ in directories}) == len(directories)


def test_destructive_system_targets_require_confirmation():
    directories = {
        name: needs_confirmation
        for name, _, _, needs_confirmation in config.get_temp_dirs()
    }

    assert directories["Live Kernel Reports"] is True
    assert directories["Event Logs"] is True
    assert directories["Windows.old"] is True


def test_cleanup_list_is_grouped_in_logical_order():
    names = [name for name, *_ in config.get_temp_dirs()]

    assert names.index("System Temp") < names.index("User Temp")
    assert names.index("User Temp") < names.index("Edge Cache")
    assert names.index("Edge Cache") < names.index("Pytest Cache")
    assert names.index("Pytest Cache") < names.index("Discord Cache")
    assert names.index("Discord Cache") < names.index("Steam HTML Cache")
    assert names.index("Steam HTML Cache") < names.index("Direct3D Shader Cache")


def test_new_cleanup_candidates_have_safe_confirmation_defaults():
    directories = {
        name: needs_confirmation
        for name, _, _, needs_confirmation in config.get_temp_dirs()
    }

    assert directories["NuGet HTTP Cache"] is False
    assert directories["NuGet Plugins Cache"] is False
    assert directories["Go Build Cache"] is True
    assert directories["Cargo Registry Cache"] is True
    assert directories["Opera Cache"] is True
    assert directories["System Error Reporting"] is True


def test_glob_targets_only_return_existing_directories(tmp_path, monkeypatch):
    cache = tmp_path / "Product2026.2" / "caches"
    cache.mkdir(parents=True)
    (tmp_path / "Product2025.1").mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    target = {
        "name": "IDE Cache",
        "path": r"%LOCALAPPDATA%\*\caches",
        "description": "description",
        "confirm": True,
    }

    assert config._expand_entry(target, {"LOCALAPPDATA": str(tmp_path)}) == [
        ("IDE Cache (Product2026.2)", str(cache), "description", True)
    ]


def test_installed_version_matches_pyproject():
    from importlib.metadata import version

    import tomllib

    with open("pyproject.toml", "rb") as project:
        assert version("pc-cleaner") == tomllib.load(project)["project"]["version"]


def test_targets_with_unset_variables_are_dropped():
    target = {"name": "X", "path": r"%LOCALAPPDATA%\x", "description": "d"}

    assert config._expand_entry(target, {}) == []


def test_system_variables_come_from_windows_when_environment_is_missing(monkeypatch):
    monkeypatch.delenv("SystemRoot", raising=False)
    monkeypatch.setattr(paths, "_windows_directory", lambda: r"C:\Windows")
    target = {"name": "X", "path": r"%SystemRoot%\Temp", "description": "d"}

    assert config._expand_entry(target) == [("X", r"C:\Windows\Temp", "d", False)]


def test_cleanup_targets_file_is_valid_and_has_no_duplicates():
    targets = config._load_targets()
    names = [target["name"] for target in targets]

    assert len(names) == len(set(names))
    assert all(
        set(target) <= {"name", "path", "description", "confirm"}
        and target["path"].startswith("%")
        for target in targets
    )


def test_targets_are_read_from_pyinstaller_bundle(monkeypatch, tmp_path):
    monkeypatch.setattr(config.sys, "_MEIPASS", str(tmp_path), raising=False)

    assert config._targets_path() == tmp_path / "src"


def test_trusted_path_skips_empty_roots_and_cross_drive_errors(monkeypatch):
    monkeypatch.setattr(paths, "_windows_directory", lambda: r"C:\Windows")
    monkeypatch.setattr(paths, "get_trusted_roots", lambda: ("", r"D:\Allowed"))

    assert paths.is_trusted_cleanup_path(r"C:\Untrusted") is False


def test_known_folder_and_windows_directory_failures_raise(monkeypatch):
    monkeypatch.setattr(
        paths.ctypes.windll.kernel32,
        "GetWindowsDirectoryW",
        lambda *_: 0,
    )
    with pytest.raises(OSError, match="Windows directory"):
        paths._windows_directory()

    monkeypatch.setattr(
        paths.ctypes.windll.shell32,
        "SHGetFolderPathW",
        lambda *_: 1,
    )
    with pytest.raises(OSError, match="known folder"):
        paths._known_folder(0x1A)


def test_reparse_free_path_rejects_reparse_ancestor(monkeypatch):
    def fake_lstat(path):
        attributes = (
            paths.stat.FILE_ATTRIBUTE_REPARSE_POINT if path.name == "junction" else 0
        )
        return SimpleNamespace(st_file_attributes=attributes)

    monkeypatch.setattr(paths.Path, "lstat", fake_lstat)
    monkeypatch.setattr(paths.Path, "is_symlink", lambda *_: False)

    assert (
        paths.is_reparse_free_path(r"C:\Trusted\junction\cache", r"C:\Trusted") is False
    )


def test_reparse_free_path_rejects_paths_outside_root():
    assert paths.is_reparse_free_path(r"D:\Elsewhere", r"C:\Trusted") is False


def test_get_temp_dirs_includes_redirected_temp_variables(monkeypatch, tmp_path):
    local = tmp_path / "Local"
    redirected = tmp_path / "Redirected" / "Temp"
    redirected.mkdir(parents=True)
    monkeypatch.setenv("TEMP", str(redirected))
    monkeypatch.setenv("TMP", str(redirected))
    monkeypatch.setattr(
        config, "get_cleanup_variables", lambda: {"LOCALAPPDATA": str(local)}
    )
    monkeypatch.setattr(paths, "_windows_directory", lambda: r"C:\Windows")
    monkeypatch.setattr(paths, "get_trusted_roots", lambda: (str(tmp_path),))

    extras = [
        entry for entry in config.get_temp_dirs() if entry[0].startswith("User Temp (%")
    ]
    assert len(extras) == 1
    assert extras[0][0] == "User Temp (%TEMP%)"
    assert extras[0][1] == str(redirected)
    assert str(redirected) in extras[0][2]
    assert extras[0][3] is True


def test_get_skipped_dirs_reports_existing_untrusted_targets(monkeypatch, tmp_path):
    local = tmp_path / "Local"
    (local / "Temp").mkdir(parents=True)
    monkeypatch.setenv("TEMP", str(local / "Temp"))
    monkeypatch.setenv("TMP", "")
    monkeypatch.setattr(
        config, "get_cleanup_variables", lambda: {"LOCALAPPDATA": str(local)}
    )
    monkeypatch.setattr(paths, "_windows_directory", lambda: r"C:\Windows")
    monkeypatch.setattr(paths, "get_trusted_roots", lambda: (r"C:\Windows",))

    skipped = {name for name, _, _, _ in config.get_skipped_dirs()}
    assert "User Temp" in skipped


def test_redirected_temp_rejects_profile_documents_and_relative_paths(
    monkeypatch, tmp_path
):
    local = tmp_path / "Local"
    documents = tmp_path / "Documents"
    documents.mkdir()
    monkeypatch.setattr(
        config, "get_cleanup_variables", lambda: {"LOCALAPPDATA": str(local)}
    )
    monkeypatch.setattr(paths, "get_trusted_roots", lambda: (str(tmp_path),))
    for candidate in (
        str(tmp_path),
        str(documents),
        "Temp",
        str(tmp_path / "Temp" / ".."),
    ):
        monkeypatch.setenv("TEMP", candidate)
        monkeypatch.setenv("TMP", candidate)
        assert not any(
            name.startswith("User Temp (%") for name, *_ in config.get_temp_dirs()
        )


def test_redirected_temp_does_not_duplicate_standard_temp(monkeypatch, tmp_path):
    local = tmp_path / "Local"
    redirected = tmp_path / "Redirected" / "Temp"
    redirected.mkdir(parents=True)
    monkeypatch.setattr(
        config, "get_cleanup_variables", lambda: {"LOCALAPPDATA": str(local)}
    )
    monkeypatch.setattr(paths, "get_trusted_roots", lambda: (str(tmp_path),))
    monkeypatch.setenv("TEMP", str(redirected))
    monkeypatch.setenv("TMP", str(local / "Temp"))

    names = [name for name, *_ in config.get_temp_dirs()]
    assert names.count("User Temp") == 1
    assert names.count("User Temp (%TEMP%)") == 1
    assert "User Temp (%TMP%)" not in names


def test_trusted_cleanup_path_rejects_junction_as_trusted_root(tmp_path, monkeypatch):
    outside = tmp_path / "outside"
    (outside / "Temp").mkdir(parents=True)
    junction = tmp_path / "trusted"
    _winapi.CreateJunction(str(outside), str(junction))
    monkeypatch.setattr(paths, "get_trusted_roots", lambda: (str(junction),))

    assert not paths.is_trusted_cleanup_path(str(junction / "Temp"))


def test_local_path_rejects_network_drive_before_traversal(monkeypatch):
    monkeypatch.setattr(paths.ctypes.windll.kernel32, "GetDriveTypeW", lambda *_: 4)
    assert not paths.is_local_absolute_path(r"Z:\Temp")
    assert not paths.is_local_absolute_path(r"\\server\share\Temp")


def test_glob_targets_does_not_enter_junction_profile(tmp_path):
    profiles = tmp_path / "profiles"
    profiles.mkdir()
    (profiles / "safe" / "cache").mkdir(parents=True)
    outside = tmp_path / "outside"
    (outside / "cache").mkdir(parents=True)
    _winapi.CreateJunction(str(outside), str(profiles / "junction"))
    target = {
        "name": "Cache",
        "path": r"%LOCALAPPDATA%\profiles\*\cache",
        "description": "cache",
    }

    assert config._expand_entry(target, {"LOCALAPPDATA": str(tmp_path)}) == [
        ("Cache (safe)", str(profiles / "safe" / "cache"), "cache", False)
    ]


def test_cleanup_targets_preserve_poetry_virtualenvs_and_exclude_unsafe_caches(
    tmp_path,
):
    targets = config._load_targets()
    names = {target["name"] for target in targets}
    assert not {"uv Cache", "Visual Studio Cache", "Zoom Cache"} & names
    root = tmp_path / "pypoetry" / "Cache"
    env = root / "virtualenvs" / "project" / "pyvenv.cfg"
    env.parent.mkdir(parents=True)
    env.write_bytes(b"keep")
    for directory in (root / "artifacts", root / "cache"):
        directory.mkdir()
        (directory / "item").write_bytes(b"cache")
    poetry = [target for target in targets if target["name"].startswith("Poetry ")]
    assert len(poetry) == 2
    for target in poetry:
        name, path, _, _ = config._expand_entry(
            target, {"LOCALAPPDATA": str(tmp_path)}
        )[0]
        FolderCleaner().clear_folder(paths.Path(path), name)

    assert env.read_bytes() == b"keep"
    assert not list((root / "artifacts").iterdir())
    assert not list((root / "cache").iterdir())
