"""Textual interface for the DiskSee sample browser."""

import subprocess
from pathlib import Path

from rich.text import Text
from textual import events, on
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal
from textual.widgets import DataTable, Static

from .sample import HOME, HOME_ENTRY, ROOT, ROOT_ENTRIES, TOTAL, USED
from .theme import load_theme


def format_size(size: int) -> str:
    for unit, divisor in (("GiB", 1024 ** 3), ("MiB", 1024 ** 2), ("KiB", 1024)):
        if size >= divisor:
            return f"{size / divisor:.1f}".removesuffix(".0") + f" {unit}"
    return f"{size} B"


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
    """Browse the sample directory tree and display storage usage."""

    TITLE = "DiskSee"
    CSS_PATH = "disksee.tcss"
    ENABLE_COMMAND_PALETTE = False
    BINDINGS = [
        Binding("enter", "open_directory", "Open"),
        Binding("backspace", "parent_directory", "Parent"),
        Binding("q", "quit", "Quit"),
    ]

    def __init__(self, theme_path: Path | None = None) -> None:
        super().__init__(ansi_color=True)
        self.theme_path = theme_path or Path.home() / ".local/state/omarchy/current/theme/colors.toml"
        self.path = HOME
        self.entries = HOME_ENTRY.children
        self.folder_icon, self.file_icon = entry_icons()
        self.apply_palette()

    def compose(self) -> ComposeResult:
        with Horizontal(id="top"):
            yield Static(" DiskSee ", id="brand", markup=False)
            yield Static("Sample scan complete", id="scan-status", markup=False)
        with Horizontal(id="storage"):
            yield Static(id="total", classes="metric", markup=False)
            yield Static(id="used", classes="metric", markup=False)
            yield Static(id="available", classes="metric", markup=False)
        yield Static(id="capacity", markup=False)
        with Horizontal(id="location"):
            yield Static(str(self.path), id="directory", markup=False)
            yield Static(id="directory-size", markup=False)
        yield DataTable(id="entries", cursor_type="row", cell_padding=0)
        yield Static(id="shortcuts", markup=False)

    def on_mount(self) -> None:
        self.query_one(DataTable).focus()
        self.draw_entries()
        self.set_interval(1, self.refresh_palette)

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
        self.query_one("#scan-status", Static).update(
            "Sample" if width < 31 else "Sample scan complete"
        )
        accent = self._palette.accent
        muted = self._palette.variables["disksee-muted"]
        compact_shortcuts = width < 40
        shortcuts = Text()
        for key, description in (
            ("↑↓", "Move" if compact_shortcuts else "Browse"),
            ("↵", "Open"),
            ("⌫", "Up" if compact_shortcuts else "Parent"),
            ("Q", "Quit"),
        ):
            if shortcuts:
                shortcuts.append("  " if compact_shortcuts else "   ")
            shortcuts.append(key, style=f"bold {accent}")
            if width >= 30:
                shortcuts.append(f" {description}")
        self.query_one("#shortcuts", Static).update(shortcuts)
        for widget_id, label, amount in (
            ("total", "Total", TOTAL),
            ("used", "Used", USED),
            ("available", "Free" if width < 30 else "Available", TOTAL - USED),
        ):
            size = format_size(amount)
            if width < 26:
                size = size.replace(" GiB", "G")
            metric = Text()
            metric.append(f"{label}\n", style=muted)
            metric.append(size, style="bold")
            self.query_one(f"#{widget_id}", Static).update(metric)
        capacity_width = max(1, width - 12)
        total_bar = usage_bar(USED / TOTAL, capacity_width, accent, muted)
        total_bar.append(f"  {USED / TOTAL:.0%} used", style="bold")
        self.query_one("#capacity", Static).update(total_bar)
        total = sum(entry.size for entry in self.entries)
        directory_size = format_size(total)
        path_width = max(1, width - 3 - len(directory_size))
        path = str(self.path)
        if len(path) > path_width:
            path = "…" + path[len(path) - path_width + 1:]
        self.query_one("#directory", Static).update(path)
        self.query_one("#directory-size", Static).update(directory_size)

        share_width = 5 if width < 28 else (6 if compact else 8)
        size_width = 7 if width < 28 else (9 if compact else 11)
        bar_width = max(3, min(22, width // 4, width - size_width - share_width - 7))
        name_width = max(4, width - size_width - bar_width - share_width - (11 if padded else 3))
        table.clear(columns=True)
        table.cell_padding = int(padded)
        for label, column_width in (
            ("Name", name_width), ("Size", size_width),
            ("Usage" if bar_width >= 5 else "Use", bar_width), ("%", share_width),
        ):
            table.add_column(label.rjust(column_width) if label == "Size" else label, width=column_width)
        for entry in self.entries:
            fraction = entry.size / total if total else 0
            name = Text()
            if entry.children is None:
                name.append(f"{self.file_icon} ", style=muted)
            else:
                name.append(f"{self.folder_icon} ", style=accent)
            name.append(entry.name)
            name.truncate(name_width, overflow="ellipsis")
            table.add_row(
                name,
                format_size(entry.size).rjust(size_width),
                usage_bar(fraction, bar_width, accent, muted),
                f"{fraction:5.1%}",
            )
        table.move_cursor(row=min(selected, max(0, table.row_count - 1)))

    def action_open_directory(self) -> None:
        table = self.query_one(DataTable)
        if table.row_count:
            self.open_row(table.cursor_row)

    @on(DataTable.RowSelected)
    def row_selected(self, event: DataTable.RowSelected) -> None:
        self.open_row(event.cursor_row)

    def open_row(self, row: int) -> None:
        entry = self.entries[row]
        if entry.children is not None:
            self.path /= entry.name
            self.entries = entry.children
            self.draw_entries(selected=0)

    def action_parent_directory(self) -> None:
        if self.path == ROOT:
            return
        previous = self.path.name
        self.path = self.path.parent
        self.entries = ROOT_ENTRIES
        for part in self.path.parts[1:]:
            self.entries = next(entry.children for entry in self.entries if entry.name == part)
        index = next(i for i, entry in enumerate(self.entries) if entry.name == previous)
        self.draw_entries(selected=index)
