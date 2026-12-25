import subprocess
from pathlib import Path
from unittest.mock import Mock

from src.cleaner import DNS_CHOICE_KEY, Cleaner
from src.presets import cleanup_choice_key


def test_clear_folder_delegates_to_folder_cleaner(tmp_path, monkeypatch):
    service = Mock()
    service.clear_folder.return_value = 23
    constructor = Mock(return_value=service)
    monkeypatch.setattr("src.cleaner.FolderCleaner", constructor)
    cleaner = Cleaner(dry_run=True)

    assert cleaner.clear_folder(tmp_path, "Cache") == 23
    constructor.assert_called_once_with(True, cleaner.print_status)
    service.clear_folder.assert_called_once_with(tmp_path, "Cache")


def test_clear_recycle_bin_delegates_to_recycle_bin_cleaner(monkeypatch):
    service = Mock()
    service.clear_recycle_bin.return_value = 23
    constructor = Mock(return_value=service)
    monkeypatch.setattr("src.cleaner.RecycleBinCleaner", constructor)
    cleaner = Cleaner(dry_run=True)

    assert cleaner.clear_recycle_bin() == 23
    constructor.assert_called_once_with(True, cleaner.print_status)
    service.clear_recycle_bin.assert_called_once_with()


def test_flush_dns_skips_when_not_confirmed(monkeypatch):
    cleaner = Cleaner()
    status_mock = Mock()
    monkeypatch.setattr("src.cleaner.get_user_confirmation", lambda *_: False)
    monkeypatch.setattr(cleaner, "print_status", status_mock)
    run_mock = Mock()
    monkeypatch.setattr("src.cleaner.subprocess.run", run_mock)

    cleaner.flush_dns()

    run_mock.assert_not_called()
    assert "Skipping DNS Flush" in status_mock.call_args.args[0]


def test_flush_dns_reports_success_and_failure(monkeypatch):
    cleaner = Cleaner()
    status_mock = Mock()
    monkeypatch.setattr("src.cleaner.get_user_confirmation", lambda *_: True)
    monkeypatch.setattr(cleaner, "print_status", status_mock)
    run_mock = Mock()
    monkeypatch.setattr("src.cleaner.subprocess.run", run_mock)

    system_directory = Path(r"C:\Windows\System32")
    monkeypatch.setattr("src.cleaner.get_system_directory", lambda: system_directory)
    cleaner.flush_dns()
    run_mock.assert_called_once_with(
        [str(system_directory / "ipconfig.exe"), "/flushdns"],
        check=True,
        cwd=system_directory,
    )
    assert any("successfully" in call.args[0] for call in status_mock.call_args_list)

    monkeypatch.setattr(
        "src.cleaner.subprocess.run",
        Mock(side_effect=subprocess.CalledProcessError(1, "ipconfig")),
    )
    cleaner.flush_dns()
    assert any("Failed to flush" in call.args[0] for call in status_mock.call_args_list)


def test_run_skips_declined_entries_and_prints_total(monkeypatch, capsys):
    preset_store = Mock(load=Mock(return_value=None), save=Mock(return_value=True))
    cleaner = Cleaner(preset_store=preset_store)
    status_mock = Mock()
    monkeypatch.setattr(
        "src.cleaner.get_temp_dirs",
        lambda: [("Safe", "safe", "", False), ("Ask", "ask", "", True)],
    )
    monkeypatch.setattr("src.cleaner.get_user_confirmation", lambda *_: False)
    monkeypatch.setattr(cleaner, "clear_folder", lambda *_: 2048)
    monkeypatch.setattr(cleaner, "flush_dns", Mock())
    monkeypatch.setattr(cleaner, "print_status", status_mock)
    monkeypatch.setattr("builtins.input", lambda _: "")

    cleaner.run()

    assert cleaner.total_deleted_size == 2048
    assert any("Skipping Ask" in call.args[0] for call in status_mock.call_args_list)
    assert "Total data removed: 2.00 KB" in capsys.readouterr().out
    preset_store.save.assert_called_once_with(
        {cleanup_choice_key("Ask", "ask"): False, DNS_CHOICE_KEY: False}
    )


def test_print_status_delegates_to_shared_utility(monkeypatch):
    status_mock = Mock()
    monkeypatch.setattr("src.cleaner.print_status", status_mock)

    Cleaner().print_status("message", error=True, emoji="[❗]")

    status_mock.assert_called_once_with("message", error=True, emoji="[❗]")


def test_prepare_preset_uses_saved_choices_after_english_prompt(monkeypatch):
    choices = {DNS_CHOICE_KEY: True}
    store = Mock(load=Mock(return_value=choices), save=Mock(return_value=True))
    cleaner = Cleaner(preset_store=store)
    prompt_mock = Mock(return_value=True)
    monkeypatch.setattr("src.cleaner.get_yes_no", prompt_mock)
    monkeypatch.setattr(cleaner, "print_status", Mock())

    cleaner._prepare_preset()

    prompt_mock.assert_called_once_with("Use the last preset? (y/n): ")
    assert cleaner._use_preset is True
    assert cleaner._preset_choices == choices


def test_prepare_preset_starts_fresh_when_saved_preset_is_declined(monkeypatch):
    store = Mock(
        load=Mock(return_value={DNS_CHOICE_KEY: True}), save=Mock(return_value=True)
    )
    cleaner = Cleaner(preset_store=store)
    monkeypatch.setattr("src.cleaner.get_yes_no", lambda *_: False)

    cleaner._prepare_preset()

    assert cleaner._use_preset is False
    assert cleaner._preset_choices == {}


def test_choose_reuses_present_choice_and_prompts_for_new_target(monkeypatch):
    cleaner = Cleaner()
    cleaner._use_preset = True
    cleaner._preset_choices = {"known": False}
    confirmation = Mock(return_value=True)
    monkeypatch.setattr("src.cleaner.get_user_confirmation", confirmation)

    assert cleaner._choose("known", "Known", "Description") is False
    confirmation.assert_not_called()
    assert cleaner._choose("new", "New", "Description") is True
    assert cleaner._preset_choices["new"] is True


def test_save_preset_warns_without_stopping_cleanup(monkeypatch):
    store = Mock(load=Mock(return_value=None), save=Mock(return_value=False))
    cleaner = Cleaner(preset_store=store)
    status_mock = Mock()
    monkeypatch.setattr(cleaner, "print_status", status_mock)

    cleaner._save_preset()

    assert any(
        "Could not save" in call.args[0] and call.kwargs["error"] is True
        for call in status_mock.call_args_list
    )


def test_run_routes_recycle_bin_to_shell_api(monkeypatch):
    store = Mock(load=Mock(return_value=None), save=Mock(return_value=True))
    cleaner = Cleaner(preset_store=store)
    recycle_mock = Mock(return_value=1024)
    folder_mock = Mock(return_value=2048)
    monkeypatch.setattr(
        "src.cleaner.get_temp_dirs",
        lambda: [
            ("Recycle Bin", r"C:\\$Recycle.Bin", "all drives", False),
            ("Cache", r"C:\\Cache", "cache", False),
        ],
    )
    monkeypatch.setattr(cleaner, "clear_recycle_bin", recycle_mock)
    monkeypatch.setattr(cleaner, "clear_folder", folder_mock)
    monkeypatch.setattr(cleaner, "flush_dns", Mock())
    monkeypatch.setattr(cleaner, "print_status", Mock())
    monkeypatch.setattr("src.cleaner.get_user_confirmation", lambda *_: False)
    monkeypatch.setattr("builtins.input", lambda *_: "")

    cleaner.run()

    recycle_mock.assert_called_once_with()
    folder_mock.assert_called_once()
    assert cleaner.total_deleted_size == 3072


def test_run_continues_when_recycle_bin_api_fails(monkeypatch):
    store = Mock(load=Mock(return_value=None), save=Mock(return_value=True))
    cleaner = Cleaner(preset_store=store)
    status_mock = Mock()
    monkeypatch.setattr(
        "src.cleaner.get_temp_dirs",
        lambda: [("Recycle Bin", r"C:\\$Recycle.Bin", "all drives", False)],
    )
    monkeypatch.setattr(
        cleaner, "clear_recycle_bin", Mock(side_effect=OSError("denied"))
    )
    monkeypatch.setattr(cleaner, "flush_dns", Mock())
    monkeypatch.setattr(cleaner, "print_status", status_mock)
    monkeypatch.setattr("src.cleaner.get_user_confirmation", lambda *_: False)
    monkeypatch.setattr("builtins.input", lambda *_: "")

    cleaner.run()

    assert cleaner.total_deleted_size == 0
    assert any(
        "Failed to clean Recycle Bin" in call.args[0]
        for call in status_mock.call_args_list
    )
    assert not any(
        "Removed 0 B from Recycle Bin" in call.args[0]
        for call in status_mock.call_args_list
    )


def test_dry_run_never_executes_dns_or_saves_preset(tmp_path, monkeypatch, capsys):
    store = Mock(load=Mock(return_value={DNS_CHOICE_KEY: True}), save=Mock())
    file = tmp_path / "keep.txt"
    file.write_bytes(b"abc")
    cleaner = Cleaner(dry_run=True, preset_store=store)
    status = Mock()
    run = Mock()
    monkeypatch.setattr("src.cleaner.get_skipped_dirs", list)
    monkeypatch.setattr(
        "src.cleaner.get_temp_dirs", lambda: [("Cache", str(tmp_path), "", True)]
    )
    monkeypatch.setattr("src.cleaner.get_yes_no", lambda *_: True)
    monkeypatch.setattr("src.cleaner.get_user_confirmation", lambda *_: True)
    monkeypatch.setattr("src.cleaner.subprocess.run", run)
    monkeypatch.setattr("builtins.input", lambda *_: "")
    monkeypatch.setattr(cleaner, "print_status", status)

    cleaner.run()
    cleaner.flush_dns(True)

    assert file.read_bytes() == b"abc"
    assert cleaner.total_deleted_size == 3
    assert "Total estimated size: 3.00 B" in capsys.readouterr().out
    run.assert_not_called()
    store.save.assert_not_called()


def test_run_reports_cleanup_targets_rejected_by_trust_check(monkeypatch):
    cleaner = Cleaner(preset_store=Mock(load=Mock(return_value=None), save=Mock()))
    status_mock = Mock()
    monkeypatch.setattr(cleaner, "print_status", status_mock)
    monkeypatch.setattr(
        "src.cleaner.get_skipped_dirs",
        lambda: [("User Temp", r"C:\Users\X\AppData\Local\Temp", "d", False)],
    )
    monkeypatch.setattr("src.cleaner.get_temp_dirs", list)
    monkeypatch.setattr("src.cleaner.get_user_confirmation", lambda *_: False)
    monkeypatch.setattr("builtins.input", lambda *_: "")

    cleaner.run()

    assert any(
        "Skipping User Temp" in call.args[0] and call.kwargs["error"]
        for call in status_mock.call_args_list
    )


def test_prepare_preset_warns_about_old_schema_and_still_uses_it(monkeypatch):
    store = Mock(load=Mock(return_value={"k": True}), warning="old schema v1")
    cleaner = Cleaner(preset_store=store)
    status_mock = Mock()
    monkeypatch.setattr(cleaner, "print_status", status_mock)
    monkeypatch.setattr("src.cleaner.get_yes_no", lambda _: True)

    cleaner._prepare_preset()

    assert cleaner._preset_choices == {"k": True}
    assert cleaner._use_preset is True
    assert status_mock.call_args_list[0].args[0] == "old schema v1"
