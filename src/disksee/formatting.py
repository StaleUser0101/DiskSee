"""Render filesystem values for a terminal."""

from rich.cells import cell_len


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


def fit_path(value: str, width: int) -> str:
    path = display_name(value)
    if cell_len(path) <= width:
        return path
    start = max(0, len(path) - width + 1)
    while cell_len(path[start:]) >= width:
        start += 1
    return "…" + path[start:]
