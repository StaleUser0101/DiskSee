import asyncio
import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from threading import Event
from time import sleep
from types import SimpleNamespace
from unittest.mock import patch

from textual.widgets import DataTable, Static
from textual.containers import VerticalScroll

from disksee.app import DiskSee, EntryLabel, format_size
from disksee.cli import main
from disksee.shortcut_help import ShortcutHelp
from disksee.scanner import scan
from disksee.theme import FALLBACK, load_theme


class ThemeTests(unittest.TestCase):
    def test_missing_invalid_and_custom_palette(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "colors.toml"
            self.assertEqual(load_theme(path), FALLBACK)
            path.write_text("background = [", encoding="utf-8")
            self.assertEqual(load_theme(path), FALLBACK)
            path.write_text(
                'background = "f3efe7"\nforeground = "#242424"\n'
                'accent = "#2d6094"\nmode = "light"\nselection = "#c3d5e3"\n',
                encoding="utf-8",
            )
            theme = load_theme(path)
            self.assertEqual(theme.background, "#f3efe7")
            self.assertEqual(theme.primary, "#2d6094")
            self.assertEqual(theme.variables["disksee-selection"], "#c3d5e3")
            self.assertFalse(theme.dark)


async def wait_for_scan(app, pilot):
    async with asyncio.timeout(5):
        while app.scan_stop is not None:
            await pilot.pause()


class CommandLineTests(unittest.TestCase):
    def test_rejects_network_path_before_opening_interface(self):
        stderr = io.StringIO()
        with (
            patch.object(sys, "argv", ["disksee", "/mnt/remote/folder"]),
            patch("disksee.cli.excluded_storage_mounts", return_value={Path("/mnt/remote")}),
            patch("disksee.app.DiskSee") as app,
            redirect_stderr(stderr),
            self.assertRaises(SystemExit) as exit_error,
        ):
            main()
        self.assertEqual(exit_error.exception.code, 2)
        self.assertIn("Network or unverified storage is not supported", stderr.getvalue())
        app.assert_not_called()


class InterfaceTests(unittest.IsolatedAsyncioTestCase):
    async def test_flat_table_formats_names_only_as_needed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for index in range(300):
                (root / f"entry-{index:03}").touch()
            rendered = set()
            original = EntryLabel.__rich__

            def record(label):
                rendered.add(label.entry.path.name)
                return original(label)

            with patch.object(EntryLabel, "__rich__", record):
                app = DiskSee(path=root, theme_path=root / "colors.toml")
                async with app.run_test(size=(80, 24)) as pilot:
                    await wait_for_scan(app, pilot)
                    await pilot.pause()
                    self.assertEqual(app.query_one(DataTable).row_count, 300)
                    self.assertGreater(len(rendered), 0)
                    self.assertLess(len(rendered), 100)
                    await pilot.press("ctrl+end")
                    await pilot.pause()
                    self.assertEqual(app.selected_path(), root / "entry-299")
                    self.assertIn("entry-299", rendered)

    async def test_remote_path_rejection_and_navigation_recheck(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            changed_mount = root / "folder"
            changed_mount.mkdir()
            excluded = set()
            with patch("disksee.scanner.excluded_storage_mounts", return_value=excluded):
                app = DiskSee(path=root, theme_path=root / "colors.toml")
                async with app.run_test(size=(100, 28)) as pilot:
                    await wait_for_scan(app, pilot)
                    self.assertEqual(app.selected_path(), changed_mount)
                    excluded.add(changed_mount)
                    await pilot.press("enter")
                    await wait_for_scan(app, pilot)
                    self.assertIn("Network or unverified storage", app.query_one("#scan-status", Static).content)
                    self.assertIsNone(app.result.capacity)
                    await pilot.press("backspace")
                    await wait_for_scan(app, pilot)
                    self.assertEqual(app.path, root)
                    self.assertEqual(app.query_one(DataTable).row_count, 0)
                    self.assertEqual(app.result.progress.skipped_filesystems, 1)

    async def test_full_dashboard_and_table_fit_very_narrow_terminals(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "one").write_bytes(b"x")
            stats = SimpleNamespace(f_frsize=1024, f_blocks=100, f_bfree=0, f_bavail=0)
            with patch("disksee.scanner.os.fstatvfs", return_value=stats):
                app = DiskSee(path=root, theme_path=root / "colors.toml")
                async with app.run_test(size=(100, 28)) as pilot:
                    await wait_for_scan(app, pilot)
                    table = app.query_one(DataTable)
                    capacity = app.query_one("#capacity", Static)
                    for width in (100, 22, 20, 16):
                        await pilot.resize_terminal(width, 10)
                        await pilot.pause()
                        update = app.screen._compositor.render_update(full=True)
                        line = "".join(strip.text for strip in update.strips[capacity.region.y])
                        self.assertIn("100% used", line)
                        self.assertLessEqual(table.virtual_size.width, table.size.width)
                        self.assertEqual(app.selected_path(), root / "one")
                    self.assertEqual(len(table.columns), 3)

    async def test_shortcut_help_layout_and_modal_key_isolation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "folder").mkdir()
            with patch("disksee.app.scan", wraps=scan) as scan_mock:
                app = DiskSee(path=root, theme_path=root / "colors.toml")
                async with app.run_test(size=(100, 28)) as pilot:
                    await wait_for_scan(app, pilot)
                    footer = app.query_one("#shortcuts", Static).content.plain
                    for label in ("Move", "Open", "Up", "Refresh", "Drives", "Help", "Quit"):
                        self.assertIn(label, footer)
                    for label in ("Sort", "Size Mode", "Hidden"):
                        self.assertNotIn(label, footer)

                    def rendered_header():
                        update = app.screen._compositor.render_update(
                            full=True, screen_stack=app._background_screens,
                        )
                        return "".join(strip.text for strip in update.strips[0])

                    await pilot.pause()
                    header = rendered_header()
                    self.assertTrue(header.endswith("Scan complete "))
                    await pilot.press("question_mark")
                    help_screen = app.screen
                    self.assertIsInstance(help_screen, ShortcutHelp)
                    self.assertEqual(help_screen.query_one(".disksee-dialog-title", Static).content, "Keyboard Shortcuts")
                    navigation = help_screen.query_one("#shortcut-navigation")
                    display = help_screen.query_one("#shortcut-display")
                    self.assertGreater(display.region.x, navigation.region.x)
                    self.assertEqual(display.region.y, navigation.region.y)
                    self.assertEqual(rendered_header(), header)
                    scroll = help_screen.query_one(VerticalScroll)
                    self.assertEqual(scroll.max_scroll_y, 0)
                    help_footer = help_screen.query_one("#shortcut-help-footer", Static)
                    self.assertEqual(help_footer.content.plain, "Esc / ? Close")
                    self.assertEqual(help_footer.content.spans[0].style, f"bold {app.current_theme.accent}")
                    for group, terms in (
                        ("navigation", ("Enter", "Backspace", "PgDn", "Ctrl+End", "Refresh", "drive")),
                        ("display", ("Sort", "apparent", "dotfiles")),
                        ("general", ("Esc", "Ctrl+Q", "keyboard help")),
                    ):
                        text = help_screen.query_one(f"#shortcut-{group}-keys", Static).content.plain
                        for term in terms:
                            self.assertIn(term, text)

                    await pilot.press("s", "o", "a", "h", "r", "d", "q", "ctrl+q", "enter", "backspace")
                    self.assertIs(app.screen, help_screen)
                    self.assertEqual(app.path, root)
                    self.assertEqual((app.sort_mode, app.sort_direction), ("size", "↓"))
                    self.assertTrue(app.show_hidden)
                    self.assertFalse(app.apparent_size)
                    self.assertEqual(scan_mock.call_count, 1)

                    await pilot.resize_terminal(60, 36)
                    await pilot.pause()
                    self.assertEqual(scroll.max_scroll_y, 0)
                    self.assertGreater(display.region.y, navigation.region.y)
                    await pilot.resize_terminal(32, 10)
                    await pilot.pause()
                    self.assertEqual(display.region.x, navigation.region.x)
                    self.assertGreater(display.region.y, navigation.region.y)
                    self.assertGreater(scroll.max_scroll_y, 0)
                    self.assertEqual(help_footer.content.plain, "Esc / ? Close")
                    await pilot.press("end")
                    await pilot.pause(0.3)
                    self.assertGreater(scroll.scroll_y, 0)
                    self.assertLessEqual(help_screen.query_one("#shortcut-dialog").region.bottom, 10)
                    await pilot.press("escape")
                    self.assertIs(app.screen, app.default_screen)
                    await pilot.press("question_mark", "question_mark")
                    self.assertIs(app.screen, app.default_screen)
                    await pilot.press("h")
                    self.assertFalse(app.show_hidden)

    async def test_hidden_toggle_filters_rows_without_changing_usage(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            visible = root / "visible"
            hidden_dir = root / ".folder"
            visible.mkdir()
            hidden_dir.mkdir()
            (visible / ".only").write_bytes(b"x" * 8192)
            hidden_file = root / ".large"
            hidden_file.write_bytes(b"x" * 65536)

            with patch("disksee.app.scan", wraps=scan) as scan_mock:
                app = DiskSee(path=root, theme_path=root / "colors.toml")
                async with app.run_test(size=(100, 28)) as pilot:
                    await wait_for_scan(app, pilot)
                    table = app.query_one(DataTable)
                    status = app.query_one("#scan-status", Static)
                    size = app.query_one("#directory-size", Static)
                    self.assertEqual({entry.path for entry in app.visible_entries}, {visible, hidden_dir, hidden_file})
                    visible_row = next(i for i, entry in enumerate(app.visible_entries) if entry.path == visible)
                    table.move_cursor(row=visible_row)
                    original_total = size.content
                    original_share = table.get_row_at(visible_row)[3]
                    self.assertLess(float(original_share.strip("% ")), 100)

                    await pilot.press("h")
                    self.assertEqual(table.row_count, 1)
                    self.assertEqual(app.selected_path(), visible)
                    self.assertEqual(table.get_row_at(0)[3], original_share)
                    self.assertEqual(size.content, original_total)
                    self.assertIn("Hidden entries not shown", status.content)
                    await pilot.press("s", "a")
                    self.assertEqual(app.selected_path(), visible)
                    self.assertEqual(scan_mock.call_count, 1)

                    await pilot.press("enter")
                    await wait_for_scan(app, pilot)
                    self.assertEqual(app.path, visible)
                    self.assertEqual(table.row_count, 0)
                    self.assertIn("Only hidden entries", status.content)
                    await pilot.press("enter")
                    self.assertEqual(scan_mock.call_count, 2)
                    (visible / ".new").touch()
                    await pilot.press("r")
                    await wait_for_scan(app, pilot)
                    self.assertEqual(table.row_count, 0)
                    self.assertEqual(len(app.entries), 2)

                    await pilot.resize_terminal(22, 10)
                    await pilot.pause()
                    self.assertIn("H−", status.content)
                    await pilot.press("backspace")
                    await wait_for_scan(app, pilot)
                    self.assertEqual(app.selected_path(), visible)
                    self.assertEqual(table.row_count, 1)
                    await pilot.press("h")
                    self.assertEqual(table.row_count, 3)
                    self.assertEqual(app.selected_path(), visible)
                    index = next(i for i, entry in enumerate(app.visible_entries) if entry.path == hidden_file)
                    table.move_cursor(row=index)
                    await pilot.press("h")
                    self.assertEqual(app.selected_path(), visible)
                    self.assertEqual(scan_mock.call_count, 4)

    async def test_size_mode_uses_cached_results_and_survives_navigation_and_refresh(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / "folder"
            folder.mkdir()
            sparse = folder / "sparse"
            with sparse.open("wb") as file:
                file.truncate(8 * 1024 * 1024)
            dense = root / "dense"
            dense.write_bytes(b"x" * 131072)

            with patch("disksee.app.scan", wraps=scan) as scan_mock:
                app = DiskSee(path=root, theme_path=root / "colors.toml")
                async with app.run_test(size=(100, 28)) as pilot:
                    await wait_for_scan(app, pilot)
                    table = app.query_one(DataTable)
                    dashboard = ("total", "used", "available", "capacity")
                    actual = [app.query_one(f"#{key}", Static).content for key in dashboard]
                    self.assertEqual([entry.path for entry in app.entries], [dense, folder])
                    table.move_cursor(row=1)
                    old_bar = table.get_row_at(1)[2].plain
                    await pilot.press("a")
                    self.assertEqual([entry.path for entry in app.entries], [folder, dense])
                    self.assertEqual(app.selected_path(), folder)
                    size = app.entries[0].usage.apparent_bytes
                    total = app.result.usage.apparent_bytes
                    size_label = app.query_one("#directory-size", Static)
                    self.assertEqual(size_label.content, f"Apparent: {format_size(total)}")
                    self.assertEqual(table.get_row_at(0)[1].strip(), format_size(size))
                    self.assertEqual(table.get_row_at(0)[3], f"{size / total:5.1%}")
                    self.assertNotEqual(table.get_row_at(0)[2].plain, old_bar)
                    self.assertEqual(actual, [app.query_one(f"#{key}", Static).content for key in dashboard])
                    self.assertEqual(scan_mock.call_count, 1)

                    await pilot.resize_terminal(22, 10)
                    await pilot.pause()
                    self.assertTrue(size_label.content.startswith("Apparent: "))
                    self.assertLessEqual(len(size_label.content), size_label.size.width)
                    self.assertLessEqual(size_label.region.right, 21)
                    await pilot.resize_terminal(100, 28)
                    await pilot.pause()

                    await pilot.press("enter")
                    await wait_for_scan(app, pilot)
                    self.assertEqual(app.path, folder)
                    self.assertEqual(table.get_row_at(0)[1].strip(), "8 MiB")
                    with sparse.open("r+b") as file:
                        file.truncate(16 * 1024 * 1024)
                    await pilot.press("r")
                    await wait_for_scan(app, pilot)
                    self.assertEqual(table.get_row_at(0)[1].strip(), "16 MiB")
                    self.assertEqual(app.selected_path(), sparse)
                    await pilot.press("backspace")
                    await wait_for_scan(app, pilot)
                    self.assertEqual(app.selected_path(), folder)
                    self.assertTrue(app.apparent_size)
                    await pilot.press("a")
                    self.assertEqual([entry.path for entry in app.entries], [dense, folder])
                    self.assertEqual(app.selected_path(), folder)
                    self.assertEqual(scan_mock.call_count, 4)

    async def test_refresh_updates_usage_capacity_counts_and_selection(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / "alpha"
            folder.mkdir()
            (root / "beta").write_bytes(b"beta")
            capacities = [
                SimpleNamespace(f_frsize=1024, f_blocks=total, f_bfree=free, f_bavail=available)
                for total, free, available in ((100, 50, 40), (200, 80, 70), (300, 100, 90))
            ]

            with patch("disksee.scanner.os.fstatvfs", side_effect=capacities) as capacity:
                app = DiskSee(path=root, theme_path=root / "colors.toml")
                async with app.run_test(size=(100, 28)) as pilot:
                    await wait_for_scan(app, pilot)
                    await pilot.press("s", "o")
                    table = app.query_one(DataTable)
                    table.move_cursor(row=1)
                    self.assertEqual(app.selected_path(), folder)
                    old_size = app.entries[1].usage.allocated_bytes
                    (folder / "payload").write_bytes(b"x" * 32768)
                    (root / "gamma").touch()
                    await pilot.press("r")
                    await wait_for_scan(app, pilot)

                    self.assertEqual(app.path, root)
                    self.assertEqual([entry.path.name for entry in app.entries], ["gamma", "beta", "alpha"])
                    self.assertEqual(app.selected_path(), folder)
                    self.assertEqual((app.sort_mode, app.sort_direction), ("name", "↓"))
                    refreshed = app.entries[table.cursor_row]
                    self.assertEqual(refreshed.item_count, 1)
                    size = refreshed.usage.allocated_bytes
                    self.assertGreater(size, old_size)
                    self.assertEqual(table.get_row_at(table.cursor_row)[1].strip(), format_size(size))
                    total = app.result.usage.allocated_bytes
                    self.assertEqual(table.get_row_at(table.cursor_row)[3], f"{size / total:5.1%}")
                    for metric, amount in (("total", 200), ("used", 120), ("available", 70)):
                        self.assertIn(f"{amount} KiB", app.query_one(f"#{metric}", Static).render().plain)
                    self.assertIn("R Refresh", app.query_one("#shortcuts", Static).content.plain)

                    (folder / "payload").unlink()
                    folder.rmdir()
                    await pilot.press("r")
                    await wait_for_scan(app, pilot)
                    self.assertEqual(app.selected_path(), root / "gamma")
                    self.assertEqual(capacity.call_count, 3)

    async def test_refresh_cancels_without_overlapping_scans(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "folder").mkdir()
            release = Event()
            attempts = []

            def slow_refresh(path, **options):
                attempts.append(path)
                report = options["on_progress"]

                def wait_after_progress(progress):
                    if progress.entries_seen:
                        sleep(0.11)
                        report(progress)
                        release.wait()
                    else:
                        report(progress)

                if len(attempts) == 2:
                    options["on_progress"] = wait_after_progress
                return scan(path, **options)

            with patch("disksee.app.scan", side_effect=slow_refresh):
                app = DiskSee(path=root, theme_path=root / "colors.toml")
                async with app.run_test(size=(100, 28)) as pilot:
                    await wait_for_scan(app, pilot)
                    try:
                        await pilot.press("r")
                        async with asyncio.timeout(3):
                            while app.scan_progress.entries_seen == 0:
                                await pilot.pause()
                        status = app.query_one("#scan-status", Static)
                        self.assertIn("Scanning · 1", status.content)
                        self.assertEqual(app.query_one(DataTable).row_count, 1)
                        await pilot.press("r", "enter", "backspace", "escape", "r")
                        self.assertIn("Cancelling scan", status.content)
                        self.assertEqual(attempts, [root, root])
                    finally:
                        release.set()
                    await wait_for_scan(app, pilot)
                    self.assertTrue(app.result.cancelled)
                    await pilot.press("r")
                    await wait_for_scan(app, pilot)
                    self.assertFalse(app.result.cancelled)
                    self.assertEqual(attempts, [root, root, root])

    async def test_sorting_preserves_selection_and_does_not_scan(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / "Zulu"
            nested = folder / "nested"
            nested.mkdir(parents=True)
            (nested / "entry").write_bytes(b"x" * 8192)
            (folder / "alpha").touch()
            (root / "Beta").write_bytes(b"x" * 262144)
            (root / "aardvark").touch()

            with patch("disksee.app.scan", wraps=scan) as scan_mock:
                app = DiskSee(path=root, theme_path=root / "colors.toml")
                async with app.run_test(size=(100, 28)) as pilot:
                    await wait_for_scan(app, pilot)
                    table = app.query_one(DataTable)

                    def names():
                        return [entry.path.name for entry in app.entries]

                    def selected():
                        return names()[table.cursor_row]

                    def headings():
                        return [column.label.plain.strip() for column in table.columns.values()]

                    self.assertEqual(names(), ["Beta", "Zulu", "aardvark"])
                    self.assertIn("Size ↓", headings())
                    table.move_cursor(row=1)
                    await pilot.press("s")
                    self.assertEqual(names(), ["aardvark", "Beta", "Zulu"])
                    self.assertEqual(selected(), "Zulu")
                    self.assertIn("Name ↑", headings())
                    await pilot.press("o")
                    self.assertEqual(names(), ["Zulu", "Beta", "aardvark"])
                    self.assertIn("Name ↓", headings())
                    await pilot.press("n", "c")
                    self.assertEqual(names(), ["Zulu", "Beta", "aardvark"])
                    await pilot.press("s")
                    self.assertEqual(names(), ["Beta", "Zulu", "aardvark"])
                    self.assertIn("Size ↓", headings())
                    self.assertEqual(selected(), "Zulu")
                    await pilot.press("o")
                    self.assertEqual(names(), ["aardvark", "Zulu", "Beta"])
                    self.assertIn("Size ↑", headings())
                    self.assertEqual(scan_mock.call_count, 1)

                    await pilot.press("s")
                    self.assertEqual(names(), ["aardvark", "Beta", "Zulu"])
                    self.assertIn("Name ↑", headings())
                    await pilot.press("o")
                    self.assertEqual(selected(), "Zulu")
                    await pilot.resize_terminal(22, 10)
                    await pilot.pause()
                    self.assertTrue(headings()[0].endswith("↓"))
                    self.assertEqual(len(table.columns), 4)
                    self.assertEqual(scan_mock.call_count, 1)

                    await pilot.press("enter")
                    await wait_for_scan(app, pilot)
                    self.assertEqual(app.path, folder)
                    self.assertEqual(names(), ["nested", "alpha"])
                    await pilot.press("backspace")
                    await wait_for_scan(app, pilot)
                    self.assertEqual(app.path, root)
                    self.assertEqual(names(), ["Zulu", "Beta", "aardvark"])
                    self.assertEqual(selected(), "Zulu")
                    self.assertEqual(scan_mock.call_count, 3)

    async def test_navigation_and_resize(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            projects = root / "Projects"
            workbench = projects / "workbench"
            workbench.mkdir(parents=True)
            (workbench / "file").write_bytes(b"x" * 65536)
            (root / ".hidden").write_bytes(b"hidden")
            app = DiskSee(root / "colors.toml", path=root)
            async with app.run_test(size=(100, 28)) as pilot:
                await wait_for_scan(app, pilot)
                table = app.query_one(DataTable)
                self.assertEqual(table.row_count, 2)
                self.assertEqual(app.query_one("#directory", Static).content, str(root))
                self.assertEqual([entry.path.name for entry in app.entries], ["Projects", ".hidden"])
                size = app.entries[0].usage.allocated_bytes
                total = app.result.usage.allocated_bytes
                self.assertEqual(table.get_row_at(0)[1].strip(), format_size(size))
                self.assertEqual(table.get_row_at(0)[3], f"{size / total:5.1%}")
                self.assertEqual(app.query_one("#directory-size", Static).content, f"Allocated: {format_size(total)}")
                for metric in ("total", "used", "available"):
                    amount = getattr(app.result.capacity, f"{metric}_bytes")
                    self.assertIn(format_size(amount), app.query_one(f"#{metric}", Static).render().plain)
                await pilot.press("enter")
                await wait_for_scan(app, pilot)
                self.assertEqual(app.path, projects)
                await pilot.press("enter")
                await wait_for_scan(app, pilot)
                self.assertEqual(app.path, workbench)
                await pilot.press("enter")
                self.assertEqual(app.path, workbench)
                await pilot.press("backspace")
                await wait_for_scan(app, pilot)
                self.assertEqual(app.path, projects)
                await pilot.press("backspace")
                await wait_for_scan(app, pilot)
                self.assertEqual(app.path, root)
                await pilot.press("down")
                for width, height in ((48, 17), (32, 12), (22, 10), (100, 28)):
                    await pilot.resize_terminal(width, height)
                    await pilot.pause()
                    self.assertEqual(table.cursor_row, 1)
                    self.assertEqual(len(table.columns), 4)
                    self.assertLessEqual(table.virtual_size.width, width - 2)
                    self.assertGreater(table.size.height, 1)
                await pilot.press("q")

    async def test_palette_refresh_preserves_selection(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "colors.toml"
            root = Path(directory)
            (root / "first").touch()
            (root / "second").touch()
            app = DiskSee(path, path=root)
            async with app.run_test() as pilot:
                await wait_for_scan(app, pilot)
                await pilot.press("down")
                path.write_text(
                    'background = "#fafafa"\nforeground = "#222222"\nmode = "light"\n',
                    encoding="utf-8",
                )
                app.refresh_palette()
                await pilot.pause()
                self.assertEqual(app.theme, "omarchy")
                self.assertEqual(app.query_one(DataTable).cursor_row, 1)
                path.unlink()
                app.refresh_palette()
                self.assertEqual(app.theme, FALLBACK.name)

    async def test_home_default_and_empty_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch("disksee.app.Path.home", return_value=root):
                app = DiskSee()
            async with app.run_test() as pilot:
                await wait_for_scan(app, pilot)
                self.assertEqual(app.path, root)
                self.assertEqual(app.query_one(DataTable).row_count, 0)
                self.assertEqual(app.query_one("#scan-status", Static).content, "Empty directory")
                await pilot.press("enter")
                self.assertEqual(app.path, root)

    async def test_inaccessible_directory_has_incomplete_status_and_row(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "blocked").mkdir()
            (root / "accessible").touch()
            real_open = os.open

            def open_directory(name, flags, *, dir_fd=None):
                if name == "blocked" and flags & os.O_DIRECTORY:
                    raise PermissionError("denied")
                return real_open(name, flags, dir_fd=dir_fd)

            with patch("disksee.scanner.os.open", side_effect=open_directory):
                app = DiskSee(root / "colors.toml", path=root)
                async with app.run_test() as pilot:
                    await wait_for_scan(app, pilot)
                    self.assertIn("Incomplete", app.query_one("#scan-status", Static).content)
                    table = app.query_one(DataTable)
                    self.assertEqual(table.row_count, 2)
                    index = next(i for i, entry in enumerate(app.entries) if entry.path.name == "blocked")
                    self.assertTrue(table.get_row_at(index)[0].plain.startswith("! "))
                    table.move_cursor(row=index)
                    await pilot.press("enter")
                    await wait_for_scan(app, pilot)
                    self.assertEqual(app.path, root / "blocked")
                    self.assertEqual(table.row_count, 0)
                    self.assertIn("Incomplete", app.query_one("#scan-status", Static).content)

    async def test_live_progress_and_escape_cancellation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "payload").write_bytes(b"partial")

            def slow_scan(path, **options):
                report = options["on_progress"]
                should_cancel = options["should_cancel"]

                def pause_after_entry(progress):
                    if progress.entries_seen and not should_cancel():
                        sleep(0.11)
                        report(progress)
                        for _ in range(300):
                            if should_cancel():
                                break
                            sleep(0.01)
                    else:
                        report(progress)

                options["on_progress"] = pause_after_entry
                return scan(path, **options)

            with patch("disksee.app.scan", side_effect=slow_scan):
                app = DiskSee(root / "colors.toml", path=root)
                async with app.run_test() as pilot:
                    async with asyncio.timeout(2):
                        while app.scan_progress.entries_seen == 0:
                            await pilot.pause()
                    self.assertIn("Scanning · 1", app.query_one("#scan-status", Static).content)
                    await pilot.press("escape")
                    await wait_for_scan(app, pilot)
                    self.assertTrue(app.result.cancelled)
                    self.assertIn("partial totals", app.query_one("#scan-status", Static).content)
                    self.assertEqual(app.query_one(DataTable).row_count, 1)
