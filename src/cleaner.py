from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Optional

from src.cleanup.filesystem import FolderCleaner
from src.cleanup.windows import RecycleBinCleaner
from src.config import get_skipped_dirs, get_temp_dirs
from src.paths import get_system_directory
from src.presets import PresetStore, cleanup_choice_key
from src.utils import (
    console,
    convert_size,
    get_user_confirmation,
    get_yes_no,
    print_status,
    print_summary,
)

DNS_CHOICE_KEY = "action:flush-dns"


class Cleaner:
    def __init__(
        self, dry_run: bool = False, preset_store: Optional[PresetStore] = None
    ):
        self.dry_run = dry_run
        self.total_deleted_size: int = 0
        self.preset_store = preset_store
        self._preset_choices: dict[str, bool] = {}
        self._use_preset = False

    def print_status(
        self, message: str, error: bool = False, emoji: str = "[🧹]"
    ) -> None:
        print_status(message, error=error, emoji=emoji)

    def clear_folder(self, folder: Path, name: str) -> int:
        return FolderCleaner(self.dry_run, self.print_status).clear_folder(folder, name)

    def clear_recycle_bin(self) -> int:
        return RecycleBinCleaner(self.dry_run, self.print_status).clear_recycle_bin()

    def _choose(self, key: str, name: str, description: str) -> bool:
        if self._use_preset and key in self._preset_choices:
            return self._preset_choices[key]
        choice = get_user_confirmation(name, description)
        self._preset_choices[key] = choice
        return choice

    def _prepare_preset(self) -> None:
        if self.preset_store is None:
            self.preset_store = PresetStore()
        saved_choices = self.preset_store.load()
        warning = getattr(self.preset_store, "warning", None)
        if saved_choices is not None and isinstance(warning, str):
            self.print_status(warning, error=True, emoji="[❗]")
        if saved_choices is not None and get_yes_no("Use the last preset? (y/n): "):
            self._preset_choices = saved_choices
            self._use_preset = True
            self.print_status("Using the last saved preset\n", emoji="[💽]")
        else:
            self._preset_choices = {}
            self._use_preset = False

    def _save_preset(self) -> None:
        if self.preset_store is None:
            self.preset_store = PresetStore()
        if not self.preset_store.save(self._preset_choices):
            self.print_status(
                "Could not save the cleanup preset", error=True, emoji="[❗]"
            )

    def flush_dns(self, should_flush: Optional[bool] = None) -> None:
        if self.dry_run:
            return
        if should_flush is None:
            should_flush = get_user_confirmation(
                "DNS Cache", "Flush DNS resolver cache"
            )
        if not should_flush:
            self.print_status("Skipping DNS Flush\n", emoji="[💽]")
            return

        self.print_status("Flushing DNS cache...", emoji="[💽]")
        try:
            system_directory = get_system_directory()
            subprocess.run(
                [str(system_directory / "ipconfig.exe"), "/flushdns"],
                check=True,
                cwd=system_directory,
            )
            self.print_status("DNS cache flushed successfully\n", emoji="[✅]")
        except (subprocess.CalledProcessError, OSError):
            self.print_status("Failed to flush DNS cache.\n", error=True, emoji="[❗]")

    def run(self) -> None:
        self._prepare_preset()
        for name, path, _, _ in get_skipped_dirs():
            self.print_status(
                f"Skipping {name} ({path}): unsafe cleanup path or behind a junction/symlink",
                error=True,
                emoji="[❗]",
            )
        for name, path, description, needs_confirmation in get_temp_dirs():
            if needs_confirmation:
                key = cleanup_choice_key(name, path)
                if not self._choose(key, name, description):
                    self.print_status(f"Skipping {name}\n", emoji="[💽]")
                    continue

            action = "Estimating" if self.dry_run else "Cleaning"
            self.print_status(f"{action} {name} ({path})...", emoji="[💽]")
            try:
                with console.status(f"{action}...", spinner="line"):
                    size = (
                        self.clear_recycle_bin()
                        if name == "Recycle Bin"
                        else self.clear_folder(Path(path), name)
                    )
            except OSError as error:
                self.print_status(
                    f"Failed to clean {name}: {error}", error=True, emoji="[❗]"
                )
                continue
            self.total_deleted_size += size
            action = "Estimated" if self.dry_run else "Removed"
            self.print_status(
                f"{action} {convert_size(size)} from {name}\n", emoji="[✅]"
            )

        if not self.dry_run:
            should_flush_dns = self._choose(
                DNS_CHOICE_KEY, "DNS Cache", "Flush DNS resolver cache"
            )
            self.flush_dns(should_flush_dns)
            self._save_preset()

        total_label = "Total estimated size" if self.dry_run else "Total data removed"
        print_summary(f"{total_label}: {convert_size(self.total_deleted_size)}")
        input("Press Enter to exit...")
