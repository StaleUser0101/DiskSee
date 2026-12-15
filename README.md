# DiskSee

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/disksee-logo-dark.png">
  <source media="(prefers-color-scheme: light)" srcset="assets/disksee-logo-light.png">
  <img src="assets/disksee-logo-light.png" alt="DiskSee — See where your space goes." width="720">
</picture>

DiskSee is a read-only terminal disk usage analyzer for Linux inspired by ncdu. DiskSee scans directories in the background and displays allocated disk space.

DiskSee is designed for inspecting local disk usage. File and directory deletion, search, and network storage support are intentionally outside the project's scope.

## Screenshots

### Disk usage overview

<img src="docs/screenshots/main.png" alt="DiskSee shows total, used, and available filesystem space above a demo directory sorted by allocated size, with a usage bar for each folder." width="900">

*Find what takes up space at a glance. Each row shows its share of the current directory's total.*

### Alternate Omarchy theme

<img src="docs/screenshots/alternate-theme.png" alt="The same disk usage overview in a blue and violet Omarchy palette with a transparent terminal background." width="760">

*DiskSee follows the active Omarchy palette and preserves terminal transparency.*

### Drives picker

<img src="docs/screenshots/drives.png" alt="The Drives dialog lists the root, boot, and home mount points with their filesystem types, capacities, and percentages used." width="760">

*Press **D** to browse mounted local storage and select a drive to scan.*

### Keyboard shortcuts

<img src="docs/screenshots/help.png" alt="The Keyboard Shortcuts dialog groups commands under Navigation, Display, and General in a two-column layout." width="760">

*Press **?** to open the full shortcut reference.*

## Install on Linux

DiskSee 0.2.0 includes [automatic launcher icon colors](#launcher-icon-020) on Omarchy.

Run the quick installer from an interactive terminal as your regular user.

```sh
curl -fsSL https://raw.githubusercontent.com/StaleUser0101/DiskSee/main/install.sh | bash
```

To inspect the script before running it, download it first and open it with your editor or pager.

```sh
curl -fsSLo disksee-install.sh https://raw.githubusercontent.com/StaleUser0101/DiskSee/main/install.sh
less disksee-install.sh
bash disksee-install.sh --quick
```

The installer checks the latest stable release and asks for confirmation. Omarchy, CachyOS, and other Arch-based distributions default to Pacman. The native package must match your system Python, and Pacman must be able to resolve its dependencies. Other Linux distributions use the per-user installer with Python 3.11 or newer, `venv`, `ensurepip`, and access to PyPI. Pass `--quick --standalone` to the downloaded script to select the per-user method on Arch.

When switching to Pacman, the installer verifies the native command before deactivating the per-user command and launcher. It prints the location of the previous release and its uninstaller so you can remove the recovery copy. When switching to the per-user installation, the native package stays installed as a fallback. Run `~/.local/bin/disksee` to select the per-user copy explicitly.

### Omarchy, CachyOS, and Arch-based distributions

The native Arch package is the recommended installation method on Omarchy, CachyOS, and other Arch-based distributions with compatible dependencies. The release package was built for system Python 3.14 and requires Rich 14.2 through 15.x, Textual 8.2.8 through 8.x, and `hicolor-icon-theme`. Pacman manages these dependencies. The native package has been manually tested on Omarchy and CachyOS, and removal was tested on Omarchy.

Download [disksee-0.2.0-1-any.pkg.tar.zst](https://github.com/StaleUser0101/DiskSee/releases/download/v0.2.0/disksee-0.2.0-1-any.pkg.tar.zst) and [SHA256SUMS-arch](https://github.com/StaleUser0101/DiskSee/releases/download/v0.2.0/SHA256SUMS-arch) into the same directory. Both files are attached to the [DiskSee v0.2.0 GitHub release](https://github.com/StaleUser0101/DiskSee/releases/tag/v0.2.0).

From the download directory, verify the package against the Arch checksum manifest.

```sh
sha256sum -c SHA256SUMS-arch
```

If verification reports `disksee-0.2.0-1-any.pkg.tar.zst: OK`, install the package and check the version.

```sh
sudo pacman -U disksee-0.2.0-1-any.pkg.tar.zst
disksee --version
```

Remove DiskSee with Pacman. Shared dependencies stay installed.

```sh
sudo pacman -R disksee
```

#### Migrate from a standalone installation

Close DiskSee and uninstall the per-user copy before installing the native package. Use the original `XDG_DATA_HOME` setting and run the standalone uninstaller without sudo.

```sh
"${XDG_DATA_HOME:-$HOME/.local/share}/disksee/current/uninstall.sh"
```

You can also run `./uninstall.sh` from the extracted standalone release. The uninstaller removes the managed copy in `~/.local/bin` and its per-user launcher and icon. The per-user command can take precedence depending on your `PATH`, and the per-user launcher can take precedence in the application menu. After installing the native package, run `command -v disksee` in a fresh shell to confirm it resolves to `/usr/bin/disksee`.

### Standalone per-user installation

Use the standalone installer on other Linux distributions or when the native Arch package's dependencies are unavailable. Use Python 3.11 or newer with `venv` and `ensurepip`. On Debian or Ubuntu, the `python3-venv` package provides virtual environment support. On Omarchy or Arch, use the distribution's `python` package. The installer needs PyPI access to resolve runtime dependencies, and it also resolves build dependencies when installing from a source checkout.

Download [disksee-0.2.0-linux.tar.gz](https://github.com/StaleUser0101/DiskSee/releases/download/v0.2.0/disksee-0.2.0-linux.tar.gz) and [SHA256SUMS](https://github.com/StaleUser0101/DiskSee/releases/download/v0.2.0/SHA256SUMS) into the same directory. Run `sha256sum --ignore-missing -c SHA256SUMS` and confirm `disksee-0.2.0-linux.tar.gz: OK`.

Extract the archive and run the installer from the extracted directory. The same command works from a complete source checkout.

```sh
./install.sh
~/.local/bin/disksee
```

The installer creates a private virtual environment under `${XDG_DATA_HOME:-$HOME/.local/share}/disksee` and puts the command in `~/.local/bin`. Add that directory to your shell's `PATH` to use `disksee` by name. The desktop entry and icon go under `applications/` and `icons/hicolor/512x512/apps/` in the XDG data directory. The launcher opens DiskSee in a terminal and uses the installation's command path.

Close running DiskSee sessions before reinstalling or upgrading. Run `./install.sh` again from the desired release. The installer checks the new environment before switching the command and launcher to it. If an existing command, launcher, icon, or app directory belongs to another installation, the installer stops and identifies the conflicting path.

To uninstall, use the same `XDG_DATA_HOME` setting used at installation. Run either command below. The installed uninstall script is available even after deleting the extracted archive.

```sh
./uninstall.sh
"${XDG_DATA_HOME:-$HOME/.local/share}/disksee/current/uninstall.sh"
```

Removal deletes the managed virtual environment, launcher, icon, and installed copies of the license and notices. Keep personal files outside the generated release directories. The installer requires no sudo and leaves system Python, Omarchy themes, and desktop settings alone.

## Development setup

Use Linux and Python 3.11 or newer with `venv` and `ensurepip`.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/disksee --version
.venv/bin/disksee
.venv/bin/disksee /path/to/directory
```

### Build the native Arch package

On an Arch-based system with `base-devel` installed, run the following as a regular user from a checkout containing `PKGBUILD`.

```sh
makepkg --syncdeps
```

Pacman installs missing runtime and build dependencies, including `python-build`, `python-installer`, and `python-setuptools`. The recipe uses the v0.2.0 source archive, builds a wheel with the system Python tools, and runs the test suite. It creates `disksee-0.2.0-1-any.pkg.tar.zst` in the checkout by default. Use the same Python minor version on the build and target systems. For distribution, follow the [clean chroot build procedure](docs/arch-build.md).

### Build release artifacts

From a source checkout, install the Python `build` frontend in the development virtual environment and run the release builder. Use a fresh output directory for each build.

```sh
.venv/bin/python -m pip install build
.venv/bin/python scripts/package_release.py --output dist
(cd dist && sha256sum -c SHA256SUMS)
```

The builder produces the Linux installation archive, Python wheel, Python source distribution, and `SHA256SUMS`. The archive timestamps use `SOURCE_DATE_EPOCH` when set, with a minimum and default of 1980-01-01 UTC. Consistent artifact bytes also depend on using the same build tooling. Building artifacts is a local operation.

## Using DiskSee

DiskSee opens your home directory by default. Pass an optional directory path to start elsewhere. The dashboard shows the selected filesystem's actual total, used, and available space. The path row shows the current directory's size, including directory metadata, and labels the measurement `Allocated:` or `Apparent:`. DiskSee starts in allocated mode and sorts largest first. Percentages are relative to the directory total.

| Key | Action |
| --- | --- |
| ↑ / ↓ | Move the selection |
| ← / → | Scroll the table sideways when it overflows |
| Page Up / Page Down | Move one page up or down |
| Home / End | Scroll to the left or right edge |
| Ctrl+Home / Ctrl+End | Jump to the top or bottom |
| Enter | Open the selected directory |
| Backspace | Scan the parent directory |
| Esc | Cancel the current scan and show partial results |
| S | Toggle between size (largest first) and case-insensitive name (A–Z) |
| O | Reverse the current sort order |
| A | Toggle between allocated disk space and apparent (logical) size |
| H | Show or hide files and directories whose names start with a period |
| R | Refresh the current directory and filesystem capacity |
| D | Choose a mounted drive |
| ? | Open or close the Keyboard Shortcuts modal |
| Q / Ctrl+Q | Quit |
| Ctrl+C | Show the quit shortcut |

The main footer shows everyday navigation and actions. Press **?** for the full reference, grouped into Navigation, Display, and General. On small terminals, use the arrow keys, Page Up and Page Down, or the mouse wheel to scroll the reference. Press **Esc** or **?** to close it.

Refresh keeps the current listing visible while rescanning and preserves the sort order and selected entry if it still exists in the new results. While a scan is active, DiskSee ignores additional refresh and navigation requests until the scan finishes or cancellation is processed.

Allocated size uses the filesystem's reported block count. Apparent size uses logical length, so sparse files can appear much larger in this mode. Switching measurements uses the current scan results and updates sizes, bars, percentages, and size ordering. The measurement and selection are preserved across navigation and refresh where applicable. Entry percentages divide the entry size by the current directory total in the selected mode, including hidden contents. The filesystem dashboard stays on actual capacity in both modes.

Hidden entries are shown by default. H filters the current listing without rescanning, and the setting carries across navigation and refresh. Directory totals and usage percentages still include hidden contents. The header shows `Hidden entries not shown` (or `H−` in narrow terminals) while the filter is active.

### Drives picker

Press **D** to list mounted local storage, including internal partitions, USB drives, and SD cards. The picker shows each mount point, filesystem type, capacity, and percent used. DiskSee checks Linux mount and block-device metadata for command-line paths and in-app scans as well as the picker. It rejects paths on network filesystems such as SMB/CIFS, NFS, and SSHFS, or mounts whose backing cannot be verified. It skips those mounts during recursive scans. The picker also omits virtual mounts such as GVFS and redundant Btrfs system subvolumes, while retaining separately mounted locations such as `/home` and `/boot`.

Use **↑/↓** to move and **Enter** to scan the selected mount, or click a row. **Esc** closes the picker and keeps the current directory. Capacity checks run in the background. Choosing a drive during a scan requests cancellation before starting the new scan.

Sorting uses the current scan results and preserves the selected entry. Switching sort modes restores that mode's default direction. The sort mode and direction carry across directory navigation, and the active Name or Size column shows a direction arrow.

Background scans include hidden entries and account for symlink entries without following their targets. Each hard-linked inode contributes size once per scan, to the first name encountered. The header reports progress and identifies empty directories, incomplete scans, and cancelled scans. A `!` beside an entry indicates a filesystem error in the entry or one of its descendants.

DiskSee uses monochrome Nerd Font icons when Fontconfig detects a compatible installed Nerd Font and simple Unicode markers otherwise. The interface follows the terminal's background, including transparency if enabled in the terminal.

## Known limitations

- Navigation starts a fresh scan. The listing appears when the scan finishes or cancellation is processed.
- Large directories still keep one table row per visible entry. Rebuilding a large listing can briefly pause the interface. At very narrow widths, DiskSee shortens labels and may omit the per-entry usage bar.
- Cancellation is cooperative and takes effect between filesystem operations. A blocked filesystem call can delay both cancellation and process exit after Quit.
- Scans read the live filesystem. Files can change or disappear during a scan, and inaccessible entries can leave totals incomplete.
- Scans stay on the starting device by default. Separately mounted Btrfs subvolumes can have different device IDs and be skipped, while same-device local bind mounts can be traversed. Local-storage checks use a mount-table snapshot. They cannot guarantee detection of changes during a scan or reveal every backing layer of an overlay filesystem.
- On Btrfs, reported blocks can include the same shared extent under multiple reflinked files and can differ from the space physically used after compression. Directory totals do not estimate exclusive or reclaimable space.
- Dashboard and Drives usage percentages round `used / total`. GNU `df` instead rounds up based on `used / (used + available)`, so percentages can differ even when capacity figures agree.
- Scans do not write file data or change file metadata directly. Linux can update directory access times during read-only traversal, depending on mount settings.
- The drive picker omits mounts whose local block backing cannot be verified. A stalled device can leave its capacity check pending.

## Tests

Run the test suite from the project directory.

```sh
.venv/bin/python -m unittest discover -s tests -v
```

## Theme integration

On Omarchy 4.5.0, the applied palette is available at `~/.local/state/omarchy/current/theme/colors.toml`. Omarchy merges stock themes with user themes from `~/.config/omarchy/themes/` before publishing the active palette. Reading that palette allows stock themes, custom themes, and overrides to use the same integration.

The theme adapter reads the active palette at startup and refreshes after Omarchy replaces the theme directory. It uses the palette's colors and light or dark mode where available. Other Linux desktops and unreadable or invalid palettes use a built-in palette.

### Launcher icon (0.2.0)

On Omarchy 4.6 with Arcade or Papercraft, changing the theme recolors the usage segments and drive light even when DiskSee is closed. Stock, custom and light themes use Omarchy’s native icon palette. The shell refreshes automatically. Original, other sets without a DiskSee template, missing palettes and other Linux desktops use the orange PNG by default.

The Arch package supplies templates in the two built-in sets. The standalone installer links templates under `~/.config/omarchy/icons/{arcade,papercraft}/`, skipping existing overrides and cloned sets. Removal unlinks only managed templates. Neither method changes the selected set or installs a theme hook. If a session is unavailable during package installation or removal, Omarchy reconciles its cached icons on the next theme change.

## License

DiskSee is licensed under the [MIT License](LICENSE). Copyright (c) 2026 StaleUser0101.

Dependency licenses and attributions are listed in [Third-party notices](THIRD_PARTY_NOTICES.md).
