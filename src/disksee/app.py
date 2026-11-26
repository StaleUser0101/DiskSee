"""Textual interface for browsing disk usage."""

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from time import monotonic
from typing import Literal

from rich.cells import cell_len
from rich.text import Text
from textual import events, on
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal
from textual.message import Message
from textual.widgets import DataTable, Static
from textual.worker import get_current_worker

from .scanner import ScanEntry, ScanProgress, ScanResult, Usage, scan
from .theme import load_theme


SortMode = Literal["size", "name", "count"]


@dataclass
class ScanAdvanced(Message):
    cancellation: Event
    progress: ScanProgress


@dataclass
class ScanFinished(Message):
    cancellation: Event
    result: ScanResult
    entries: list[ScanEntry]
    incomplete: set[Path]
    select: Path | None


def format_size(size: int) -> str:
    for exponent, unit in ((6, "EiB"), (5, "PiB"), (4, "TiB"), (3, "GiB"), (2, "MiB"), (1, "KiB")):
        divisor = 1024 ** exponent
        if size >= divisor:
            return f"{size / divisor:.1f}".removesuffix(".0") + f" {unit}"
    return f"{size} B"


def display_name(value: str) -> str:
    """Render unusual path characters without sending terminal controls."""
    return "".join(
        char if char.isprintable() else char.encode("unicode_escape").decode("ascii")
        for char in value
    )


def usage_bar(fraction: float, width: int, accent: str, muted: str) -> Text:
    filled, remainder = divmod(round(fraction * width * 2), 2)
    bar = Text("━" * filled, style=accent)
    if remainder:
        bar.append("╸", style=accent)
    bar.append("─" * (width - filled - remainder), style=muted)
    return bar


def entry_icons() -> tuple[str, str]:
    """Choose Nerd Font folder and file glyphs when Fontconfig finds both."""
    try:
        fonts = subprocess.run(
            ["fc-list", ":charset=f07b f15b", "family"],
            capture_output=True,
            text=True,
            timeout=1,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return "▸", "▫"
    if "nerd font" in fonts.stdout.casefold():
        return "\uf07b", "\uf15b"
    return "▸", "▫"


class DiskSee(App):
    """Browse allocated space beneath a selected directory."""

    TITLE = "DiskSee"
    CSS_PATH = "disksee.tcss"
    ENABLE_COMMAND_PALETTE = False
    BINDINGS = [
        Binding("backspace", "parent_directory", "Parent"),
        Binding("escape", "cancel_scan", "Cancel scan"),
        Binding("s", "sort_size", "Size"),
        Binding("n", "sort_name", "Name"),
        Binding("c", "sort_count", "Count"),
        Binding("o", "reverse_sort", "Reverse"),
        Binding("q", "quit", "Quit"),
    ]

    def __init__(self, theme_path: Path | None = None, *, path: Path | None = None) -> None:
        super().__init__(ansi_color=True)
        self.theme_path = theme_path or Path.home() / ".local/state/omarchy/current/theme/colors.toml"
        self.path = (path if path is not None else Path.home()).absolute()
        self.entries: list[ScanEntry] = []
        self.incomplete: set[Path] = set()
        self.result: ScanResult | None = None
        self.scan_stop: Event | None = None
        self.scan_progress = ScanProgress(0, 0, 0)
        self.sort_mode: SortMode = "size"
        self.sort_reversed = False
        self.folder_icon, self.file_icon = entry_icons()
        self.apply_palette()

    def compose(self) -> ComposeResult:
        with Horizontal(id="top"):
            yield Static(" DiskSee ", id="brand", markup=False)
            yield Static(id="scan-status", markup=False)
        with Horizontal(id="storage"):
            yield Static(id="total", classes="metric", markup=False)
            yield Static(id="used", classes="metric", markup=False)
            yield Static(id="available", classes="metric", markup=False)
        yield Static(id="capacity", markup=False)
        with Horizontal(id="location"):
            yield Static(id="directory", markup=False)
            yield Static(id="directory-size", markup=False)
        yield DataTable(id="entries", cursor_type="row", cell_padding=0)
        yield Static(id="shortcuts", markup=False)

    def on_mount(self) -> None:
        self.query_one(DataTable).focus()
        self.start_scan(self.path)
        self.set_interval(1, self.refresh_palette)

    def start_scan(self, path: Path, select: Path | None = None) -> None:
        if self.scan_stop is not None:
            self.scan_stop.set()
        stop = self.scan_stop = Event()
        self.path = path
        self.entries = []
        self.incomplete = set()
        self.result = None
        self.scan_progress = ScanProgress(0, 0, 0)
        self.draw_entries(selected=0)
        self.run_worker(lambda: self.scan_directory(path, stop, select), thread=True, exclusive=True)

    def scan_directory(self, path: Path, stop: Event, select: Path | None) -> None:
        worker = get_current_worker()
        entries: dict[Path, ScanEntry] = {}
        incomplete: set[Path] = set()
        last_update = 0.0

        def record(entry: ScanEntry) -> None:
            if entry.path.parent == path:
                entries[entry.path] = entry

        def record_error(failed_path: Path, _error: OSError) -> None:
            relative = failed_path.relative_to(path)
            if relative.parts:
                child = path / relative.parts[0]
                incomplete.add(child)
                entries.setdefault(child, ScanEntry(child, len(relative.parts) > 1, Usage()))

        def report(progress: ScanProgress) -> None:
            nonlocal last_update
            now = monotonic()
            if not worker.is_cancelled and now - last_update >= 0.1:
                last_update = now
                self.post_message(ScanAdvanced(stop, progress))

        result = scan(
            path, on_entry=record, on_error=record_error, on_progress=report,
            should_cancel=lambda: stop.is_set() or worker.is_cancelled,
            progress_interval=1,
        )
        if not worker.is_cancelled:
            self.post_message(ScanFinished(stop, result, list(entries.values()), incomplete, select))

    @on(ScanAdvanced)
    def update_progress(self, message: ScanAdvanced) -> None:
        if message.cancellation is self.scan_stop:
            self.scan_progress = message.progress
            self.draw_status(self.size.width)

    @on(ScanFinished)
    def finish_scan(self, message: ScanFinished) -> None:
        if message.cancellation is not self.scan_stop:
            return
        self.scan_stop = None
        self.result = message.result
        self.entries = message.entries
        self.incomplete = message.incomplete
        self.scan_progress = message.result.progress
        self.sort_entries(message.select)

    def sort_entries(self, select: Path | None) -> None:
        mode = self.sort_mode

        def sort_key(entry: ScanEntry) -> tuple[int, str, str]:
            primary = 0
            if mode == "size":
                primary = -entry.usage.allocated_bytes
            elif mode == "count":
                primary = -entry.item_count
            name = entry.path.name
            return primary, name.casefold(), name

        self.entries.sort(key=sort_key, reverse=self.sort_reversed)
        selected = next((i for i, entry in enumerate(self.entries) if entry.path == select), 0)
        self.draw_entries(selected=selected)

    def change_sort(self, mode: SortMode | None = None) -> None:
        if mode == self.sort_mode:
            return
        cursor = self.query_one(DataTable).cursor_row
        selected = self.entries[cursor].path if 0 <= cursor < len(self.entries) else None
        if mode is None:
            self.sort_reversed = not self.sort_reversed
        else:
            self.sort_mode = mode
            self.sort_reversed = False
        self.sort_entries(selected)

    def action_sort_size(self) -> None:
        self.change_sort("size")

    def action_sort_name(self) -> None:
        self.change_sort("name")

    def action_sort_count(self) -> None:
        self.change_sort("count")

    def action_reverse_sort(self) -> None:
        self.change_sort()

    @property
    def sort_direction(self) -> str:
        ascending = (self.sort_mode == "name") != self.sort_reversed
        return "↑" if ascending else "↓"

    def action_cancel_scan(self) -> None:
        if self.scan_stop is not None:
            self.scan_stop.set()
            self.draw_status(self.size.width)

    def draw_status(self, width: int) -> None:
        progress = self.scan_progress
        if self.scan_stop is not None:
            if self.scan_stop.is_set():
                full, short = "Cancelling scan", "Cancelling"
            else:
                full, short = f"Scanning · {progress.entries_seen:,} entries · Esc cancels", f"Scan {progress.entries_seen:,}"
        elif self.result is not None and self.result.cancelled:
            full, short = "Scan cancelled · partial totals", "Cancelled"
        elif progress.errors or progress.skipped_filesystems:
            full = f"Incomplete · {progress.errors:,} errors · {progress.skipped_filesystems:,} mounts skipped"
            short = "Incomplete"
        elif not self.entries:
            full, short = "Empty directory", "Empty"
        else:
            full, short = "Scan complete", "Complete"
        status = self.query_one("#scan-status", Static)
        space = max(1, width - 11)
        sort_label = ""
        if self.sort_mode == "count":
            sort_label = f" · Count {self.sort_direction}"
            if len(short) + len(sort_label) > space:
                sort_label = f" C{self.sort_direction}"
        status.tooltip = full + (f" · Count {self.sort_direction}" if sort_label else "")
        space = max(0, space - len(sort_label))
        status.update((full if len(full) <= space else short[:space]) + sort_label)

    def on_resize(self, event: events.Resize) -> None:
        if self.query(DataTable):
            self.draw_entries(width=event.size.width)

    def apply_palette(self) -> bool:
        palette = load_theme(self.theme_path)
        if getattr(self, "_palette", None) == palette:
            return False
        self._palette = palette
        self.register_theme(palette)
        if self.theme == palette.name:
            self.refresh_css(animate=False)
        else:
            self.theme = palette.name
        return True

    def refresh_palette(self) -> None:
        if self.apply_palette():
            self.draw_entries()

    def draw_entries(self, selected: int | None = None, *, width: int | None = None) -> None:
        table = self.query_one(DataTable)
        selected = table.cursor_row if selected is None else selected
        width = self.size.width if width is None else width
        compact = width < 50
        padded = width >= 48
        self.screen.set_class(compact, "compact")
        self.draw_status(width)
        accent = self._palette.accent
        muted = self._palette.variables["disksee-muted"]
        self.draw_shortcuts(width, accent)
        capacity = self.result.capacity if self.result else None
        for widget_id, label, amount in (
            ("total", "Total", capacity.total_bytes if capacity else None),
            ("used", "Used", capacity.used_bytes if capacity else None),
            ("available", "Free" if width < 30 else "Available", capacity.available_bytes if capacity else None),
        ):
            size = format_size(amount) if amount is not None else "—"
            if width < 26:
                size = size.replace(" ", "").replace("iB", "")
            metric = Text()
            metric.append(f"{label}\n", style=muted)
            metric.append(size, style="bold")
            self.query_one(f"#{widget_id}", Static).update(metric)
        capacity_width = max(1, width - 12)
        fraction = capacity.used_bytes / capacity.total_bytes if capacity and capacity.total_bytes else 0
        total_bar = usage_bar(fraction, capacity_width, accent, muted)
        total_bar.append(f"  {fraction:.0%} used" if capacity else "  — used", style="bold")
        self.query_one("#capacity", Static).update(total_bar)
        total = self.result.usage.allocated_bytes if self.result else 0
        directory_size = format_size(total) if self.result else "—"
        path_width = max(1, width - 3 - len(directory_size))
        path = display_name(str(self.path))
        if cell_len(path) > path_width:
            end = len(path)
            start = max(0, end - path_width + 1)
            while cell_len(path[start:]) >= path_width:
                start += 1
            path = "…" + path[start:]
        self.query_one("#directory", Static).update(path)
        self.query_one("#directory-size", Static).update(directory_size)

        share_width = 5 if width < 28 else (6 if compact else 8)
        size_width = 7 if width < 28 else (9 if compact else 11)
        bar_width = max(3, min(22, width // 4, width - size_width - share_width - 7))
        name_width = max(4, width - size_width - bar_width - share_width - (11 if padded else 3))
        table.clear(columns=True)
        table.cell_padding = int(padded)
        name_label, size_label = "Name", "Size"
        if self.sort_mode == "name":
            name_label = f"Name {self.sort_direction}" if name_width >= 6 else f"Nm{self.sort_direction}"
        elif self.sort_mode == "size":
            size_label = f"Size {self.sort_direction}"
        for label, column_width in (
            (name_label, name_width), (size_label.rjust(size_width), size_width),
            ("Usage" if bar_width >= 5 else "Use", bar_width), ("%", share_width),
        ):
            table.add_column(label, width=column_width)
        for entry in self.entries:
            size = entry.usage.allocated_bytes
            fraction = size / total if total else 0
            name = Text()
            if entry.path in self.incomplete:
                name.append("! ", style=f"bold {accent}")
            if entry.is_directory:
                name.append(f"{self.folder_icon} ", style=accent)
            else:
                name.append(f"{self.file_icon} ", style=muted)
            name.append(display_name(entry.path.name))
            name.truncate(name_width, overflow="ellipsis")
            table.add_row(
                name,
                format_size(size).rjust(size_width),
                usage_bar(fraction, bar_width, accent, muted),
                f"{fraction:5.1%}",
            )
        table.move_cursor(row=min(selected, max(0, table.row_count - 1)))

    def draw_shortcuts(self, width: int, accent: str) -> None:
        controls = (
            ("↑↓", "Browse"), ("↵", "Open"), ("⌫", "Parent"),
            ("S", "Size"), ("N", "Name"), ("C", "Count"), ("O", "Reverse"), ("Q", "Quit"),
        )
        separator = "   "
        available = width - 2
        if cell_len(separator.join(f"{key} {label}" for key, label in controls)) > available:
            controls = (
                ("↑↓", "Move"), ("↵", "Open"), ("⌫", "Up"),
                ("S/N/C", "Sort"), ("O", "Reverse"), ("Q", "Quit"),
            )
            separator = "  "
        if cell_len(separator.join(f"{key} {label}" for key, label in controls)) > available:
            controls = tuple((key, "") for key, _ in controls)
            separator = " "
        shortcuts = Text()
        for key, label in controls:
            if shortcuts:
                shortcuts.append(separator)
            shortcuts.append(key, style=f"bold {accent}")
            if label:
                shortcuts.append(f" {label}")
        self.query_one("#shortcuts", Static).update(shortcuts)

    @on(DataTable.RowSelected)
    def row_selected(self, event: DataTable.RowSelected) -> None:
        if 0 <= event.cursor_row < len(self.entries):
            entry = self.entries[event.cursor_row]
            if entry.is_directory:
                self.start_scan(entry.path)

    def action_parent_directory(self) -> None:
        # Preserve the original spelling during the scan so symlink checks
        # happen before any ".." components are collapsed.
        path = Path(os.path.normpath(self.path))
        if path != path.parent:
            self.start_scan(path.parent, select=path)
