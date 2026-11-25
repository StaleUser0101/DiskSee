# DiskSee

DiskSee is a terminal disk usage analyzer for Linux inspired by ncdu. Version 0.1.0 is a Textual interface prototype that uses sample data to preview storage usage and directory navigation. Filesystem scanning and deletion are planned for later.

## Development setup

Use Linux and Python 3.11 or newer with `venv` and `ensurepip`.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/disksee --version
.venv/bin/disksee
```

Use ↑ and ↓ to select an entry, Enter to open a folder, Backspace to go up, or Q to quit. The dashboard shows total, used, and available sample storage. The path row shows the current directory's total size, and the listing shows each entry's size and share of that directory.

DiskSee uses monochrome Nerd Font icons when Fontconfig detects a compatible installed Nerd Font and simple Unicode markers otherwise. The interface follows the terminal's background, including transparency if enabled in the terminal.

Run the prototype tests with:

```sh
.venv/bin/python -m unittest discover -s tests -v
```

## Theme integration

On Omarchy 4.5.0, the applied palette is available at `~/.local/state/omarchy/current/theme/colors.toml`. Omarchy merges stock themes with user themes from `~/.config/omarchy/themes/` before publishing the active palette. Reading that palette allows stock themes, custom themes, and overrides to use the same integration.

The theme adapter reads the active palette at startup and refreshes after Omarchy replaces the theme directory. It uses the palette's colors and light or dark mode where available. Other Linux desktops and unreadable or invalid palettes use a built-in palette.

## License

The project declares MIT licensing. The copyright notice and license file are pending confirmation of the copyright holder before public distribution.
