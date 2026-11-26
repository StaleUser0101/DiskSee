"""Textual interface for browsing disk usage."""

import os
import subprocess
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from threading import BoundedSemaphore, Event
from time import monotonic
from typing import Literal

from rich.cells import cell_len
from rich.text import Text
from textual import events, on
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal
from textual.geometry import Size
from textual.message import Message
from textual.widgets import DataTable, Static
from textual.widgets.data_table import RowKey
from textual.worker import get_current_worker

from .formatting import display_name, fit_path, format_size
from .mounts import StoragePolicyError
from .scanner import ScanEntry, ScanProgress, ScanResult, Usage, scan
from .shortcut_help import ShortcutHelp
from .storage_picker import StoragePicker
from .theme import load_theme


SortMode = Literal["size", "name"]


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
    storage_error: str | None


class EntryTable(DataTable):
    """The browser uses explicit column widths and only single-line rows."""

    def _update_dimensions(self, new_rows: Iterable[RowKey]) -> None:
        # Textual normally measures every cell here, including off-screen rows.
        width = sum(column.get_render_width(self) for column in self.columns.values())
        self.virtual_size = Size(width, self.row_count + self.header_height)


@dataclass(slots=True)
class EntryLabel:
    entry: ScanEntry
    render: Callable[[ScanEntry], Text]

    def __rich__(self) -> Text:
        return self.render(self.entry)

    @property
    def plain(self) -> str:
        return self.__rich__().plain


def usage_bar(fraction: float, width: int, accent: str, muted: str) -> Text:
    filled, remainder = divmod(round(fraction * width * 2), 2)
    bar = Text("━" * filled, style=accent)
    if remainder:
        bar.append("╸", style=accent)
    bar.append("─" * (width - filled - remainder), style=muted)
    return bar


def nerd_font_has(charset: str) -> bool:
    try:
        fonts = subprocess.run(
            ["fc-list", f":charset={charset}", "family"],
            capture_output=True,
            text=True,
            timeout=1,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return "nerd font" in fonts.stdout.casefold()


class DiskSee(App):
    """Browse allocated space beneath a selected directory."""

    TITLE = "DiskSee"
    CSS_PATH = "disksee.tcss"
    ENABLE_COMMAND_PALETTE = False
    BINDINGS = [
        Binding("backspace", "parent_directory", "Parent"),
        Binding("escape", "cancel_scan", "Cancel scan"),
        Binding("s", "toggle_sort", "Sort"),
        Binding("o", "reverse_sort", "Reverse"),
        Binding("a", "toggle_size_mode", "Size Mode"),
        Binding("h", "toggle_hidden", "Hidden"),
        Binding("r", "refresh_directory", "Refresh"),
        Binding("d", "select_storage", "Drives"),
        Binding("question_mark", "show_shortcuts", "Help"),
        Binding("q", "quit", "Quit"),
    ]

    def __init__(self, theme_path: Path | None = None, *, path: Path | None = None) -> None:
        super().__init__(ansi_color=True)
        self.theme_path = theme_path or Path.home() / ".local/state/omarchy/current/theme/colors.toml"
        self.path = (path if path is not None else Path.home()).absolute()
        self.entries: list[ScanEntry] = []
        self.visible_entries: list[ScanEntry] = []
        self.incomplete: set[Path] = set()
        self.result: ScanResult | None = None
        self.storage_error: str | None = None
        self.scan_stop: Event | None = None
        self.pending_mount: Path | None = None
        self.capacity_slots = BoundedSemaphore(4)
        self.scan_progress = ScanProgress(0, 0, 0)
        self.sort_mode: SortMode = "size"
        self.sort_reversed = False
        self.apparent_size = False
        self.show_hidden = True
        self.folder_icon, self.file_icon = (
            ("\uf07b", "\uf15b") if nerd_font_has("f07b f15b") else ("▸", "▫")
        )
        self.drive_icon = "\uf0a0" if nerd_font_has("f0a0") else "▣"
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
        yield EntryTable(id="entries", cursor_type="row", cell_padding=0)
        yield Static(id="shortcuts", markup=False)

    def on_mount(self) -> None:
        self.query_one(DataTable).focus()
        self.start_scan(self.path)
        self.set_interval(1, self.refresh_palette)

    def start_scan(self, path: Path, select: Path | None = None) -> None:
        if self.scan_stop is not None:
            return
        stop = self.scan_stop = Event()
        self.scan_progress = ScanProgress(0, 0, 0)
        self.storage_error = None
        if path != self.path or self.result is None:
            self.path = path
            self.entries = []
            self.incomplete = set()
            self.result = None
            self.draw_entries()
        else:
            self.draw_status(self.size.width)
        self.run_worker(lambda: self.scan_directory(path, stop, select), thread=True)

    def scan_directory(self, path: Path, stop: Event, select: Path | None) -> None:
        worker = get_current_worker()
        entries: list[ScanEntry] = []
        incomplete: set[Path] = set()
        unreported: dict[Path, ScanEntry] = {}
        storage_error = None
        child_depth = len(path.parts) + 1
        last_update = 0.0

        def record(entry: ScanEntry) -> None:
            if len(entry.path.parts) == child_depth:
                entries.append(entry)
                if unreported:
                    unreported.pop(entry.path, None)

        def record_error(failed_path: Path, error: OSError) -> None:
            nonlocal storage_error
            if failed_path == path and isinstance(error, StoragePolicyError):
                storage_error = error.strerror
                return
            relative = failed_path.relative_to(path)
            if relative.parts:
                child = path / relative.parts[0]
                incomplete.add(child)
                if child not in unreported:
                    unreported[child] = ScanEntry(child, len(relative.parts) > 1, Usage())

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
            entries.extend(unreported.values())
            self.post_message(ScanFinished(stop, result, entries, incomplete, select, storage_error))

    @on(ScanAdvanced)
    def update_progress(self, message: ScanAdvanced) -> None:
        if message.cancellation is self.scan_stop:
            self.scan_progress = message.progress
            self.draw_status(self.size.width)

    @on(ScanFinished)
    def finish_scan(self, message: ScanFinished) -> None:
        if message.cancellation is not self.scan_stop:
            return
        selected = self.selected_path() if self.result is not None else message.select
        self.scan_stop = None
        if self.pending_mount is not None:
            path, self.pending_mount = self.pending_mount, None
            self.start_scan(path)
            return
        self.result = message.result
        self.storage_error = message.storage_error
        self.entries = message.entries
        self.incomplete = message.incomplete
        self.scan_progress = message.result.progress
        self.sort_entries(selected)

    def selected_path(self) -> Path | None:
        cursor = self.query_one(DataTable).cursor_row
        return self.visible_entries[cursor].path if 0 <= cursor < len(self.visible_entries) else None

    def sort_entries(self, select: Path | None) -> None:
        mode = self.sort_mode

        def sort_key(entry: ScanEntry) -> tuple[int, str, str]:
            primary = -self.size_bytes(entry.usage) if mode == "size" else 0
            name = entry.path.name
            return primary, name.casefold(), name

        self.entries.sort(key=sort_key, reverse=self.sort_reversed)
        self.draw_entries(selected=select)

    def action_toggle_sort(self) -> None:
        selected = self.selected_path()
        self.sort_mode = "name" if self.sort_mode == "size" else "size"
        self.sort_reversed = False
        self.sort_entries(selected)

    def action_reverse_sort(self) -> None:
        selected = self.selected_path()
        self.sort_reversed = not self.sort_reversed
        self.sort_entries(selected)

    def size_bytes(self, usage: Usage) -> int:
        return usage.apparent_bytes if self.apparent_size else usage.allocated_bytes

    def action_toggle_size_mode(self) -> None:
        selected = self.selected_path()
        self.apparent_size = not self.apparent_size
        self.sort_entries(selected)

    def action_toggle_hidden(self) -> None:
        self.show_hidden = not self.show_hidden
        self.draw_entries()

    @property
    def sort_direction(self) -> str:
        ascending = (self.sort_mode == "name") != self.sort_reversed
        return "↑" if ascending else "↓"

    def action_cancel_scan(self) -> None:
        if self.scan_stop is not None:
            self.scan_stop.set()
            self.draw_status(self.size.width)

    def action_refresh_directory(self) -> None:
        self.start_scan(self.path)

    def action_select_storage(self) -> None:
        self.push_screen(StoragePicker(self.capacity_slots, self.drive_icon), self.select_mount)

    def action_show_shortcuts(self) -> None:
        self.push_screen(ShortcutHelp())

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "quit" and isinstance(self.screen, ShortcutHelp):
            return False
        return super().check_action(action, parameters)

    def select_mount(self, path: Path | None) -> None:
        if path is None:
            return
        if self.scan_stop is None:
            self.start_scan(path)
        else:
            self.pending_mount = path
            self.action_cancel_scan()

    def draw_status(self, width: int) -> None:
        progress = self.scan_progress
        if self.scan_stop is not None:
            if self.scan_stop.is_set():
                full, short = "Cancelling scan", "Cancelling"
            else:
                full, short = f"Scanning · {progress.entries_seen:,} entries · Esc cancels", f"Scan {progress.entries_seen:,}"
        elif self.result is not None and self.result.cancelled:
            full, short = "Scan cancelled · partial totals", "Cancelled"
        elif self.storage_error:
            full, short = self.storage_error, "Not local"
        elif progress.errors or progress.skipped_filesystems:
            full = f"Incomplete · {progress.errors:,} errors · {progress.skipped_filesystems:,} mounts skipped"
            short = "Incomplete"
        elif not self.entries:
            full, short = "Empty directory", "Empty"
        elif not self.visible_entries:
            full, short = "Only hidden entries", "Hidden"
        else:
            full, short = "Scan complete", "Complete"
        status = self.query_one("#scan-status", Static)
        space = max(1, width - 11)
        if not self.show_hidden:
            hidden = " · Hidden entries not shown"
            status.tooltip = full + hidden
            if len(full + hidden) <= space:
                status.update(full + hidden)
            else:
                indicator = " H−"
                status.update(short[:max(0, space - len(indicator))] + indicator[-space:])
            return
        status.tooltip = full
        status.update(full if len(full) <= space else short[:space])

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
            if isinstance(self.screen, StoragePicker):
                self.screen.draw_help()
            elif isinstance(self.screen, ShortcutHelp):
                self.screen.refresh_content()

    def draw_entries(self, selected: Path | None = None, *, width: int | None = None) -> None:
        table = self.query_one(DataTable)
        selected = self.selected_path() if selected is None else selected
        self.visible_entries = self.entries if self.show_hidden else [
            entry for entry in self.entries if not entry.path.name.startswith(".")
        ]
        width = self.size.width if width is None else width
        compact = width < 50
        padded = width >= 48
        self.default_screen.set_class(compact, "compact")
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
        fraction = capacity.used_bytes / capacity.total_bytes if capacity and capacity.total_bytes else 0
        suffix = f"  {fraction:.0%} used" if capacity else "  — used"
        if len(suffix) >= width - 2:
            suffix = f" {fraction:.0%}" if capacity else " —"
        capacity_width = max(0, width - 2 - len(suffix))
        total_bar = usage_bar(fraction, capacity_width, accent, muted)
        total_bar.append(suffix, style="bold")
        self.query_one("#capacity", Static).update(total_bar)
        total = self.size_bytes(self.result.usage) if self.result else 0
        directory_size = format_size(total) if self.result else "—"
        measurement = "Apparent:" if self.apparent_size else "Allocated:"
        if len(measurement) + 1 + len(directory_size) > width - 4:
            directory_size = directory_size.replace(" ", "").replace("iB", "")
            if width < 22 and len(measurement) + 1 + len(directory_size) > width - 4:
                measurement = "Appar:" if self.apparent_size else "Alloc:"
        directory_size = f"{measurement} {directory_size}"
        path_width = max(1, width - 3 - len(directory_size))
        self.query_one("#directory", Static).update(fit_path(str(self.path), path_width))
        self.query_one("#directory-size", Static).update(directory_size)

        very_narrow = width < 22
        if very_narrow:
            share_width = 4
            size_width = min(6, max(3, width - 10))
            bar_width = 1 if width >= 17 else 0
            name_width = max(1, width - size_width - bar_width - share_width - 3)
        else:
            share_width = 5 if width < 28 else (6 if compact else 8)
            size_width = 7 if width < 28 else (9 if compact else 11)
            bar_width = max(3, min(22, width // 4, width - size_width - share_width - 7))
            name_width = max(4, width - size_width - bar_width - share_width - (11 if padded else 3))
        table.clear(columns=True)
        table.cell_padding = int(padded)
        name_label, size_label = "Name", "Size"
        if self.sort_mode == "name":
            name_label = f"Name {self.sort_direction}" if name_width >= 6 else f"Nm{self.sort_direction}"
        else:
            size_label = f"Size {self.sort_direction}"
        columns = (
            (name_label, name_width), (size_label.rjust(size_width), size_width),
            ("Usage" if bar_width >= 5 else "Use", bar_width),
            ("%", share_width),
        )
        for label, column_width in columns:
            if column_width:
                table.add_column(label[:column_width], width=column_width)

        incomplete = self.incomplete
        folder_icon, file_icon = self.folder_icon, self.file_icon

        def render_name(entry: ScanEntry) -> Text:
            name = Text()
            if entry.path in incomplete:
                name.append("! ", style=f"bold {accent}")
            if name_width >= 4:
                icon, color = (folder_icon, accent) if entry.is_directory else (file_icon, muted)
                name.append(f"{icon} ", style=color)
            name.append(display_name(entry.path.name))
            name.truncate(name_width, overflow="ellipsis")
            return name

        @lru_cache(maxsize=1024)
        def size_cell(size: int) -> str:
            formatted = format_size(size)
            if very_narrow and len(formatted) > size_width:
                formatted = formatted.replace(" ", "").replace("iB", "")
                if len(formatted) > size_width and "." in formatted:
                    formatted = formatted.split(".", 1)[0] + formatted[-1]
            return formatted.rjust(size_width)

        @lru_cache(maxsize=None)
        def bar_cell(half_cells: int) -> Text:
            return usage_bar(half_cells / (2 * bar_width), bar_width, accent, muted)

        for entry in self.visible_entries:
            size = self.size_bytes(entry.usage)
            fraction = size / total if total else 0
            cells = (EntryLabel(entry, render_name), size_cell(size))
            if bar_width:
                cells += (bar_cell(round(fraction * bar_width * 2)),)
            percentage = f"{fraction:4.0%}" if very_narrow else f"{fraction:5.1%}"
            table.add_row(*cells, percentage)
        row = next((i for i, entry in enumerate(self.visible_entries) if entry.path == selected), 0)
        table.move_cursor(row=row)

    def draw_shortcuts(self, width: int, accent: str) -> None:
        controls = (
            ("↑↓", "Move"), ("↵", "Open"), ("⌫", "Up"),
            ("R", "Refresh"), ("D", "Drives"), ("?", "Help"), ("Q", "Quit"),
        )
        separator = "   "
        available = width - 2
        if cell_len(separator.join(f"{key} {label}" for key, label in controls)) > available:
            separator = " "
        if cell_len(separator.join(f"{key} {label}".rstrip() for key, label in controls)) > available:
            separator = " "
            controls = tuple((key, "") for key, _ in controls)
        shortcuts = Text()
        for key, label in controls:
            if shortcuts:
                shortcuts.append(separator)
            shortcuts.append(key, style=f"bold {accent}")
            if label:
                shortcuts.append(f" {label}")
        shortcuts.truncate(max(1, available), overflow="crop")
        self.query_one("#shortcuts", Static).update(shortcuts)

    @on(DataTable.RowSelected)
    def row_selected(self, event: DataTable.RowSelected) -> None:
        if 0 <= event.cursor_row < len(self.visible_entries):
            entry = self.visible_entries[event.cursor_row]
            if entry.is_directory:
                self.start_scan(entry.path)

    def action_parent_directory(self) -> None:
        # Preserve the original spelling during the scan so symlink checks
        # happen before any ".." components are collapsed.
        path = Path(os.path.normpath(self.path))
        if path != path.parent:
            self.start_scan(path.parent, select=path)
