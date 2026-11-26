"""Centered picker for mounted storage."""

import os
from collections import deque
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import BoundedSemaphore, Thread

from rich.text import Text
from textual import events, on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import DataTable, Static

from .formatting import fit_path, format_size
from .mounts import Mount, discover_mounts
from .scanner import Capacity


def _probe(
    mount: Mount, results: SimpleQueue[tuple[Mount, Capacity | None]], slots: BoundedSemaphore,
) -> None:
    try:
        try:
            capacity = Capacity.from_statvfs(os.statvfs(mount.path))
        except OSError:
            capacity = None
        results.put((mount, capacity))
    finally:
        slots.release()


class StoragePicker(ModalScreen[Path | None]):
    BINDINGS = [Binding("escape", "dismiss", "Close")]
    DEFAULT_CSS = """
    StoragePicker {
        align: center middle;
        background: transparent;
    }

    #storage-dialog {
        width: 76;
        max-width: 100%;
        max-height: 100%;
        padding: 0 1;
        border: round $accent;
        background: $surface;
    }

    #storage-title, #storage-help {
        height: 1;
    }

    #storage-title {
        color: $accent;
        text-style: bold;
    }

    #storage-mounts {
        height: 1fr;
        background: transparent;
        scrollbar-size: 1 1;
    }

    #storage-mounts > .datatable--header {
        background: $surface;
        color: $foreground;
    }

    #storage-mounts > .datatable--cursor {
        background: $disksee-selection;
        color: auto;
    }
    """
    def __init__(self, slots: BoundedSemaphore, drive_icon: str) -> None:
        super().__init__()
        self.slots = slots
        self.drive_icon = drive_icon
        self.mounts: list[Mount] = []
        self.pending: deque[Mount] = deque()
        self.capacities: dict[Mount, Capacity | None] = {}
        self.results: SimpleQueue[tuple[Mount, Capacity | None]] = SimpleQueue()
        self.notice = ""

    def compose(self) -> ComposeResult:
        with Vertical(id="storage-dialog"):
            yield Static(f"{self.drive_icon} Drives", id="storage-title", markup=False)
            yield DataTable(id="storage-mounts", cursor_type="row", cell_padding=0)
            yield Static(id="storage-help", markup=False)

    def on_mount(self) -> None:
        try:
            self.mounts = discover_mounts()
        except OSError:
            self.notice = "Cannot read mounted drives"
        else:
            if not self.mounts:
                self.notice = "No mounted drives found"
        self.pending.extend(self.mounts)
        # One row per drive plus the table header, title, help, and border.
        self.query_one("#storage-dialog").styles.height = len(self.mounts) + 5
        self.query_one(DataTable).focus()
        self.draw_mounts()
        if self.mounts:
            self.probe_timer = self.set_interval(0.05, self.check_capacity)
            self.check_capacity()

    def on_resize(self, _event: events.Resize) -> None:
        if self.query(DataTable):
            self.draw_mounts()

    def draw_mounts(self) -> None:
        table = self.query_one(DataTable)
        selected = table.cursor_row
        width = max(11, min(76, self.size.width - 2) - 5)
        type_width = min(14, max(3, width // 5))
        capacity_width = min(12, max(5, width // 5))
        percent_width = 4
        path_width = max(1, width - type_width - capacity_width - percent_width)
        table.clear(columns=True)
        for label, cells, key in (
            ("Mount" if path_width >= 5 else "Path", path_width, "path"),
            ("Type" if type_width >= 4 else "FS", type_width, "type"),
            ("Capacity" if capacity_width >= 8 else "Cap", capacity_width, "capacity"),
            ("%", percent_width, "used"),
        ):
            label = label.rjust(cells) if key in {"capacity", "used"} else label[:cells]
            table.add_column(label, width=cells, key=key)
        for index, mount in enumerate(self.mounts):
            path = Text(fit_path(str(mount.path), path_width))
            filesystem = Text(mount.filesystem)
            filesystem.truncate(type_width, overflow="ellipsis")
            capacity, used = self.capacity_cells(mount, capacity_width)
            table.add_row(path, filesystem, capacity, used, key=str(index))
        table.move_cursor(row=min(selected, max(0, table.row_count - 1)))
        self.draw_help()

    def capacity_cells(self, mount: Mount, width: int) -> tuple[str, str]:
        capacity = self.capacities.get(mount)
        if capacity is None:
            return ("—" if mount in self.capacities else "…").rjust(width), "—".rjust(4)
        size = format_size(capacity.total_bytes)
        if len(size) > width:
            size = size.replace(" ", "").replace("iB", "")
            if len(size) > width and "." in size:
                size = size.split(".", 1)[0] + size[-1]
        used = f"{capacity.used_bytes / capacity.total_bytes:.0%}" if capacity.total_bytes else "—"
        return size.rjust(width), used.rjust(4)

    def check_capacity(self) -> None:
        changed = False
        while True:
            try:
                mount, capacity = self.results.get_nowait()
            except Empty:
                break
            self.capacities[mount] = capacity
            changed = True

        while self.pending and self.slots.acquire(blocking=False):
            mount = self.pending.popleft()
            # A failing removable drive must not hold up app shutdown.
            Thread(target=_probe, args=(mount, self.results, self.slots), daemon=True).start()

        if changed:
            self.notice = ""
            self.draw_mounts()
        if len(self.capacities) == len(self.mounts):
            self.probe_timer.stop()

    def draw_help(self) -> None:
        width = max(1, min(76, self.size.width - 2) - 4)
        controls = (("↑↓", "Move"), ("Enter", "Scan"), ("Esc", "Close"))
        if width < 31:
            controls = (("↑↓", "Move"), ("↵", "Scan"), ("Esc", "Close"))
        if width < 24:
            controls = (("↑↓", ""), ("↵", "Scan"), ("Esc", "Close"))
        text = Text(self.notice)
        if not self.notice:
            for key, action in controls:
                if text:
                    text.append(" · ")
                text.append(key, style=f"bold {self.app.current_theme.accent}")
                if action:
                    text.append(f" {action}")
            if len(self.capacities) < len(self.mounts):
                text.append(" · … checking")
            elif any(capacity is None for capacity in self.capacities.values()):
                text.append(" · — unavailable")
        label = self.query_one("#storage-help", Static)
        label.tooltip = text.plain
        text.truncate(width, overflow="ellipsis")
        label.update(text)

    @on(DataTable.RowSelected, "#storage-mounts")
    def choose_mount(self, event: DataTable.RowSelected) -> None:
        if 0 <= event.cursor_row < len(self.mounts):
            mount = self.mounts[event.cursor_row]
            if self.capacities.get(mount) is not None:
                self.dismiss(mount.path)
            else:
                self.notice = "Drive unavailable" if mount in self.capacities else "Checking drive…"
                self.draw_help()
