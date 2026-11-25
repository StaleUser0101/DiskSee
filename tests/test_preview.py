import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from time import sleep
from unittest.mock import patch

from textual.widgets import DataTable, Static

from disksee.app import DiskSee, format_size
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


class InterfaceTests(unittest.IsolatedAsyncioTestCase):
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
                self.assertEqual(app.query_one("#directory-size", Static).content, format_size(total))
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
