import json
import os
from unittest.mock import Mock

from src import presets
from src.presets import MAX_PRESET_SIZE, PresetStore, cleanup_choice_key


def test_cleanup_choice_key_contains_name_and_normalized_path(tmp_path):
    key = cleanup_choice_key("Cache", str(tmp_path / "folder" / ".." / "cache"))

    assert key.startswith("cleanup:Cache:")
    assert key.endswith(os.path.normcase(str(tmp_path / "cache")))


def test_preset_store_round_trip_uses_versioned_json(tmp_path):
    path = tmp_path / "PC_CLEANER" / "preset.json"
    store = PresetStore(path)
    choices = {"cleanup:Cache:C:\\Cache": True, "action:flush-dns": False}

    assert store.save(choices) is True
    assert store.load() == choices
    assert json.loads(path.read_text(encoding="utf-8"))["version"] == 1
    assert not list(path.parent.glob("*.tmp"))


def test_preset_store_rejects_invalid_choices(tmp_path):
    store = PresetStore(tmp_path / "preset.json")

    assert store.save({"not-a-bool": "yes"}) is False
    assert not store.path.exists()


def test_preset_store_ignores_missing_malformed_or_incompatible_files(tmp_path):
    path = tmp_path / "preset.json"
    store = PresetStore(path)
    assert store.load() is None

    path.write_text("not json", encoding="utf-8")
    assert store.load() is None

    path.write_text(json.dumps({"version": 99, "choices": {}}), encoding="utf-8")
    assert store.load() is None

    path.write_text(
        json.dumps({"version": 1, "choices": {"cache": "yes"}}),
        encoding="utf-8",
    )
    assert store.load() is None


def test_preset_store_ignores_oversized_file(tmp_path):
    path = tmp_path / "preset.json"
    path.write_bytes(b"x" * (MAX_PRESET_SIZE + 1))

    assert PresetStore(path).load() is None


def test_preset_store_returns_false_when_parent_cannot_be_created(
    tmp_path, monkeypatch
):
    store = PresetStore(tmp_path / "preset.json")

    def deny_creation(*_args, **_kwargs):
        raise OSError("denied")

    monkeypatch.setattr("src.presets.hold_path", deny_creation)

    assert store.save({"cache": True}) is False


def test_preset_store_cleans_temporary_file_after_replace_failure(
    tmp_path, monkeypatch
):
    store = PresetStore(tmp_path / "preset.json")
    monkeypatch.setattr(
        "src.windows_fs.replace_handle", Mock(side_effect=OSError("denied"))
    )

    assert store.save({"cache": True}) is False
    assert not list(tmp_path.glob("*.tmp"))


def test_preset_store_keeps_valid_entries_and_drops_invalid_ones(tmp_path):
    path = tmp_path / "preset.json"
    path.write_text(
        json.dumps({"version": 1, "choices": {"a": True, "b": "yes", "c": False}}),
        encoding="utf-8",
    )

    assert PresetStore(path).load() == {"a": True, "c": False}


def test_preset_store_rejects_bool_and_non_integer_versions(tmp_path):
    path = tmp_path / "preset.json"
    store = PresetStore(path)
    for version in (True, 1.0, "1", -1, None):
        path.write_text(
            json.dumps({"version": version, "choices": {"a": True}}), encoding="utf-8"
        )
        assert store.load() is None


def test_preset_store_migrates_older_versions(tmp_path, monkeypatch):
    def v1_to_v2(payload):
        return {
            "choices": {
                f"new:{key}": value for key, value in payload["choices"].items()
            }
        }

    monkeypatch.setattr(presets, "PRESET_SCHEMA_VERSION", 2)
    monkeypatch.setattr(presets, "MIGRATIONS", {1: v1_to_v2})
    path = tmp_path / "preset.json"
    path.write_text(
        json.dumps({"version": 1, "choices": {"cache": True}}), encoding="utf-8"
    )
    store = PresetStore(path)

    assert store.load() == {"new:cache": True}
    assert store.save({"new:cache": True}) is True
    assert json.loads(path.read_text(encoding="utf-8"))["version"] == 2


def test_older_preset_without_migration_still_loads_with_warning(tmp_path, monkeypatch):
    path = tmp_path / "preset.json"
    path.write_text(
        json.dumps({"version": 1, "choices": {"a": True}}), encoding="utf-8"
    )
    monkeypatch.setattr(presets, "PRESET_SCHEMA_VERSION", 3)
    monkeypatch.setattr(presets, "MIGRATIONS", {})
    store = PresetStore(path)

    assert store.load() == {"a": True}
    assert "older schema (v1, current v3)" in store.warning


def test_failing_or_invalid_migration_falls_back_to_saved_choices(
    tmp_path, monkeypatch
):
    path = tmp_path / "preset.json"
    path.write_text(
        json.dumps({"version": 1, "choices": {"a": True}}), encoding="utf-8"
    )
    monkeypatch.setattr(presets, "PRESET_SCHEMA_VERSION", 3)

    def broken(_payload):
        raise ValueError("bad")

    for migrations in ({1: broken}, {1: lambda _payload: []}):
        monkeypatch.setattr(presets, "MIGRATIONS", migrations)
        store = PresetStore(path)
        assert store.load() == {"a": True}
        assert store.warning


def test_current_preset_has_no_warning(tmp_path):
    store = PresetStore(tmp_path / "preset.json")
    store.save({"a": True})

    assert store.load() == {"a": True}
    assert store.warning is None


def test_legacy_unversioned_presets_load_with_warning(tmp_path):
    path = tmp_path / "preset.json"
    store = PresetStore(path)

    path.write_text(json.dumps({"choices": {"a": True}}), encoding="utf-8")
    assert store.load() == {"a": True}
    assert "unversioned" in store.warning

    path.write_text(json.dumps({"a": False}), encoding="utf-8")
    assert store.load() == {"a": False}
    assert store.warning

    path.write_text(
        json.dumps({"version": 0, "choices": {"a": True}}), encoding="utf-8"
    )
    assert store.load() == {"a": True}


def test_preset_store_backs_up_newer_preset_before_overwriting(tmp_path):
    path = tmp_path / "preset.json"
    newer = json.dumps({"version": 99, "choices": {"future": True}})
    path.write_text(newer, encoding="utf-8")
    store = PresetStore(path)

    assert store.load() is None
    assert store.save({"a": True}) is True
    assert (tmp_path / "preset.v99.bak").read_text(encoding="utf-8") == newer
    assert store.load() == {"a": True}


def test_preset_store_rejects_non_mapping_payloads_and_choices(tmp_path):
    path = tmp_path / "preset.json"
    store = PresetStore(path)
    path.write_text("[]", encoding="utf-8")
    assert store.load() is None
    path.write_text(json.dumps({"version": 1, "choices": []}), encoding="utf-8")
    assert store.load() is None
    assert presets._valid_choices(None) == {}


def test_preset_backup_failure_preserves_newer_preset(tmp_path, monkeypatch):
    path = tmp_path / "preset.json"
    original = json.dumps({"version": 99, "choices": {}})
    path.write_text(original, encoding="utf-8")
    monkeypatch.setattr(
        "src.presets.write_local_file", Mock(side_effect=OSError("full"))
    )

    assert PresetStore(path).save({"a": True}) is False
    assert path.read_text(encoding="utf-8") == original


def test_preset_store_preserves_newer_preset_when_backup_differs(tmp_path):
    path = tmp_path / "preset.json"
    original = json.dumps({"version": 99, "choices": {}})
    path.write_text(original, encoding="utf-8")
    backup = tmp_path / "preset.v99.bak"
    backup.write_text("different", encoding="utf-8")

    assert PresetStore(path).save({"a": True}) is False
    assert path.read_text(encoding="utf-8") == original
    assert backup.read_text(encoding="utf-8") == "different"


def test_preset_store_reuses_identical_backup_of_newer_preset(tmp_path):
    path = tmp_path / "preset.json"
    original = json.dumps({"version": 99, "choices": {}})
    path.write_text(original, encoding="utf-8")
    backup = tmp_path / "preset.v99.bak"
    backup.write_text(original, encoding="utf-8")

    assert PresetStore(path).save({"a": True}) is True
    assert backup.read_text(encoding="utf-8") == original
    assert PresetStore(path).load() == {"a": True}


def test_preset_store_releases_temporary_file_when_json_dump_fails(
    tmp_path, monkeypatch
):
    path = tmp_path / "preset.json"
    monkeypatch.setattr("src.presets.json.dumps", Mock(side_effect=ValueError("bad")))

    assert PresetStore(path).save({"a": True}) is False
    assert not path.exists()
    assert not list(tmp_path.glob("*.tmp"))


def test_preset_store_does_not_write_through_parent_junction(tmp_path):
    import _winapi

    outside = tmp_path / "outside"
    outside.mkdir()
    original = outside / "preset.json"
    original.write_text('{"version": 1, "choices": {"keep": true}}', encoding="utf-8")
    junction = tmp_path / "redirected"
    _winapi.CreateJunction(str(outside), str(junction))
    store = PresetStore(junction / "preset.json")

    assert store.load() is None
    assert store.save({"delete": True}) is False
    assert json.loads(original.read_text(encoding="utf-8"))["choices"] == {"keep": True}


def test_preset_store_does_not_replace_valid_preset_with_oversized_json(
    tmp_path, monkeypatch
):
    path = tmp_path / "preset.json"
    choices = {"я" * 10: True}
    original = json.dumps(
        {"version": 1, "choices": choices}, ensure_ascii=False, separators=(",", ":")
    )
    path.write_text(original, encoding="utf-8")
    monkeypatch.setattr(presets, "MAX_PRESET_SIZE", 64)
    store = PresetStore(path)

    assert store.load() == choices
    assert store.save(choices) is False
    assert path.read_text(encoding="utf-8") == original
    assert store.load() == choices
    assert not list(tmp_path.glob("*.tmp"))
