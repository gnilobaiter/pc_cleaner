from __future__ import annotations

import os
from importlib.metadata import version
from pathlib import Path

from rich.console import Console
from rich.panel import Panel
from rich.text import Text

console = Console()

_STATUS_STYLES = {
    "[✅]": ("OK", "green"),
    "[❓]": ("?", "yellow"),
    "[💽]": ("INFO", "cyan"),
}


def print_status(message: str, error: bool = False, emoji: str = "[🧹]") -> None:
    label, color = (
        ("WARN", "red") if error else _STATUS_STYLES.get(emoji, ("INFO", "cyan"))
    )
    line = Text()
    line.append(f"{label:>4}  ", style=f"bold {color}")
    line.append(message)
    console.print(line)


def print_banner() -> None:
    title = Text(f"PC_CLEANER v{version('pc-cleaner')}", style="bold cyan")
    title.append("\nWindows cleanup utility", style="dim")
    console.print(Panel(title, border_style="cyan", expand=False))


def print_summary(message: str) -> None:
    console.print(
        Panel(
            Text(message, style="bold green"),
            title="Cleanup summary",
            border_style="green",
            expand=False,
        )
    )


def convert_size(size_bytes: int) -> str:
    if size_bytes <= 0:
        return "0 B"
    units = ("B", "KB", "MB", "GB", "TB")
    size = float(size_bytes)
    unit_idx = 0
    while size >= 1024 and unit_idx < len(units) - 1:
        size /= 1024
        unit_idx += 1
    return f"{size:.2f} {units[unit_idx]}"


def has_access(folder: Path) -> bool:
    return folder.exists() and os.access(folder, os.R_OK | os.W_OK)


def get_user_confirmation(name: str, description: str) -> bool:
    console.print(
        Panel(
            Text(description),
            title=Text(name, style="bold yellow"),
            border_style="yellow",
            expand=False,
        )
    )
    return get_yes_no("Clear this? (y/n): ")


def get_yes_no(question: str) -> bool:
    while True:
        choice = (
            console.input(Text(f"  ?  {question}", style="bold yellow")).lower().strip()
        )
        if choice in ("y", "n"):
            return choice == "y"
        print_status("Please enter 'y' or 'n'", error=True, emoji="[❗]")
