"""Read the palette published by Omarchy and map it to a Textual theme."""

import re
import tomllib
from pathlib import Path

from textual.color import Color
from textual.theme import Theme

HEX_COLOR = re.compile(r"#?[0-9a-fA-F]{6}")


def make_theme(name, background, foreground, accent, surface, muted, selection, dark):
    return Theme(
        name=name, primary=accent, accent=accent, foreground=foreground,
        background=background, surface=surface, panel=surface, dark=dark,
        variables={"disksee-muted": muted, "disksee-selection": selection},
    )


FALLBACK = make_theme(
    "disksee", "#171b22", "#e4e8ef", "#73daca", "#222934", "#a3afbf", "#344653", True,
)


def load_theme(path: Path) -> Theme:
    """Read the current palette, including user theme overlays."""
    try:
        palette = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return FALLBACK

    def color(key, fallback=None):
        value = palette.get(key)
        if isinstance(value, str) and HEX_COLOR.fullmatch(value):
            return "#" + value.lstrip("#")
        return fallback

    background, foreground = color("background"), color("foreground")
    if not background or not foreground:
        return FALLBACK
    mode = palette.get("mode")
    dark = mode != "light" if mode in ("dark", "light") else (
        not path.with_name("light.mode").is_file() and Color.parse(background).brightness < 0.5
    )
    accent = color("accent", color("blue", color("color4", foreground)))
    base, ink = Color.parse(background), Color.parse(foreground)
    surface = color("lighter_background" if dark else "dark_background", base.blend(ink, 0.08).hex)
    muted = color("muted", base.blend(ink, 0.65).hex)
    selection = color("selection", base.blend(ink, 0.18).hex)
    return make_theme("omarchy", background, foreground, accent, surface, muted, selection, dark)
