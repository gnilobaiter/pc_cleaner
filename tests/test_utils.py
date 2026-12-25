from unittest.mock import Mock

import pytest

from src import utils


@pytest.mark.parametrize(
    ("size", "expected"),
    [
        (-1, "0 B"),
        (0, "0 B"),
        (1, "1.00 B"),
        (1000, "1000.00 B"),
        (1023, "1023.00 B"),
        (1024, "1.00 KB"),
        (1_000_000, "976.56 KB"),
        (1024**2, "1.00 MB"),
        (1024**4, "1.00 TB"),
    ],
)
def test_convert_size(size, expected):
    assert utils.convert_size(size) == expected


def test_has_access_requires_existing_readable_and_writable_path(monkeypatch, tmp_path):
    assert utils.has_access(tmp_path)
    assert not utils.has_access(tmp_path / "missing")

    monkeypatch.setattr(utils.os, "access", lambda *_: False)
    assert not utils.has_access(tmp_path)


@pytest.mark.parametrize(
    ("emoji", "error", "label", "color"),
    [
        ("[✅]", False, "OK", "green"),
        ("[❓]", False, "?", "yellow"),
        ("[💽]", False, "INFO", "cyan"),
        ("[🧹]", False, "INFO", "cyan"),
        ("[✅]", True, "WARN", "red"),
    ],
)
def test_status_renders_literal_text_with_style(
    monkeypatch, emoji, error, label, color
):
    from io import StringIO

    from rich.color import ColorSystem
    from rich.console import Console

    output = StringIO()
    monkeypatch.setattr(
        utils,
        "console",
        Console(
            file=output, force_terminal=True, color_system="standard", no_color=False
        ),
    )
    utils.print_status("C:\\[red]cache", error=error, emoji=emoji)
    rendered = output.getvalue()
    assert label in rendered
    assert "C:\\[red]cache" in rendered
    style = utils.console.get_style(f"bold {color}")
    assert style.render(f"{label:>4}  ", color_system=ColorSystem.STANDARD) in rendered


def test_banner_and_summary_show_version_and_size(capsys):
    from importlib.metadata import version

    utils.print_banner()
    utils.print_summary("Total data removed: 2.00 KB")
    output = capsys.readouterr().out
    assert f"PC_CLEANER v{version('pc-cleaner')}" in output
    assert "Windows cleanup utility" in output
    assert "Cleanup summary" in output
    assert "Total data removed: 2.00 KB" in output


@pytest.mark.parametrize(
    "answers, expected", [(["Y"], True), (["n"], False), (["wrong", "", "y"], True)]
)
def test_get_user_confirmation_retries_until_valid(
    monkeypatch, capsys, answers, expected
):
    input_mock = Mock(side_effect=answers)
    monkeypatch.setattr(utils.console, "input", input_mock)
    assert utils.get_user_confirmation("Cache [red]", "Description") is expected
    assert input_mock.call_count == len(answers)
    output = capsys.readouterr().out
    assert "Cache [red]" in output
    assert "Description" in output
    if len(answers) > 1:
        assert output.count("Please enter 'y' or 'n'") == len(answers) - 1


def test_get_yes_no_uses_custom_english_question(monkeypatch):
    input_mock = Mock(return_value="y")
    monkeypatch.setattr(utils.console, "input", input_mock)
    assert utils.get_yes_no("Use the last preset? (y/n): ") is True
    assert input_mock.call_args.args[0].plain == "  ?  Use the last preset? (y/n): "
