"""Keyboard reference for the DiskSee interface."""

from textwrap import wrap

from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Static


_SHORTCUT_GROUPS = (
    ("Navigation", (
        ("↑ / ↓", "Select entry"),
        ("← / →", "Scroll sideways"),
        ("Enter", "Open folder / scan drive"),
        ("Backspace", "Go to parent"),
        ("PgUp / PgDn", "Page up / down"),
        ("Home / End", "Left / right edge"),
        ("Ctrl+Home / Ctrl+End", "Top / bottom"),
        ("R", "Refresh directory"),
        ("D", "Choose drive"),
    )),
    ("Display", (
        ("S", "Sort by size / name"),
        ("O", "Reverse sort order"),
        ("A", "Allocated / apparent size"),
        ("H", "Show / hide dotfiles and folders"),
    )),
    ("General", (
        ("?", "Toggle keyboard help"),
        ("Esc", "Cancel scan / close modal"),
        ("Q / Ctrl+Q", "Quit"),
        ("Ctrl+C", "Show quit shortcut"),
    )),
)

_TITLE = "Keyboard Shortcuts"
_CLOSE_KEYS = "Esc / ?"
_CLOSE_LABEL = " Close"


class ShortcutHelp(ModalScreen[None]):
    BINDINGS = [Binding("escape,question_mark", "dismiss", "Close")]
    DEFAULT_CSS = """
    #shortcut-dialog {
        height: auto;
    }

    #shortcut-scroll {
        height: auto;
        background: transparent;
        scrollbar-size: 1 1;
    }

    #shortcut-columns, .shortcut-column {
        height: auto;
    }

    .shortcut-column {
        width: 1fr;
    }

    #shortcut-secondary {
        padding-left: 2;
    }

    .shortcut-heading {
        height: 1;
        color: $accent;
        text-style: bold;
    }

    .shortcut-group {
        height: auto;
    }

    #shortcut-general {
        margin-top: 1;
    }

    #shortcut-help-footer {
        height: auto;
    }

    #shortcut-columns.single-column {
        layout: vertical;
    }

    .shortcut-column.single-column {
        width: 100%;
    }

    #shortcut-secondary.single-column {
        padding: 1 0 0 0;
    }
    """

    def compose(self) -> ComposeResult:
        with Vertical(id="shortcut-dialog", classes="disksee-dialog"):
            yield Static(_TITLE, classes="disksee-dialog-title", markup=False)
            with VerticalScroll(id="shortcut-scroll"):
                with Horizontal(id="shortcut-columns"):
                    with Vertical(classes="shortcut-column"):
                        yield from self.group_widgets("Navigation")
                    with Vertical(id="shortcut-secondary", classes="shortcut-column"):
                        yield from self.group_widgets("Display")
                        yield from self.group_widgets("General")
            yield Static(id="shortcut-help-footer", markup=False)

    def group_widgets(self, heading: str) -> ComposeResult:
        yield Static(heading, id=f"shortcut-{heading.lower()}", classes="shortcut-heading", markup=False)
        yield Static(id=f"shortcut-{heading.lower()}-keys", classes="shortcut-group", markup=False)

    def on_mount(self) -> None:
        self.refresh_content()
        self.update_layout(*self.app.size)
        self.query_one(VerticalScroll).focus()

    def on_resize(self, event: events.Resize) -> None:
        self.update_layout(*event.size)

    def update_layout(self, width: int, height: int) -> None:
        self.query("#shortcut-columns, .shortcut-column").set_class(width < 72, "single-column")
        content_width = max(1, min(76, width - 2) - 4)
        chrome = 2 + len(wrap(_TITLE, content_width)) + len(wrap(_CLOSE_KEYS + _CLOSE_LABEL, content_width))
        for scroll in self.query(VerticalScroll):
            scroll.styles.max_height = max(1, height - chrome)

    def refresh_content(self) -> None:
        accent = self.app.current_theme.accent
        self.query_one("#shortcut-help-footer", Static).update(
            Text.assemble((_CLOSE_KEYS, f"bold {accent}"), _CLOSE_LABEL)
        )
        for heading, shortcuts in _SHORTCUT_GROUPS:
            text = Text()
            for key, description in shortcuts:
                if text:
                    text.append("\n")
                text.append(key, style=f"bold {accent}")
                text.append(f"  {description}")
            self.query_one(f"#shortcut-{heading.lower()}-keys", Static).update(text)
