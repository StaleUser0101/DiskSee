import tempfile
import unittest
from pathlib import Path

from textual.widgets import DataTable, Static

from disksee.app import DiskSee
from disksee.sample import ENTRIES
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


class PreviewTests(unittest.IsolatedAsyncioTestCase):
    async def test_navigation_and_resize(self):
        with tempfile.TemporaryDirectory() as directory:
            app = DiskSee(Path(directory) / "colors.toml")
            async with app.run_test(size=(100, 28)) as pilot:
                table = app.query_one(DataTable)
                self.assertEqual(table.row_count, len(ENTRIES))
                self.assertEqual(app.query_one("#directory", Static).content, "/home")
                await pilot.press("enter")
                self.assertEqual(str(app.path), "/home/Projects")
                await pilot.press("enter")
                self.assertEqual(str(app.path), "/home/Projects/workbench")
                await pilot.press("enter")
                self.assertEqual(str(app.path), "/home/Projects/workbench")
                await pilot.press("backspace", "backspace")
                await pilot.press("down")
                for width, height in ((48, 17), (32, 12), (22, 10), (100, 28)):
                    await pilot.resize_terminal(width, height)
                    await pilot.pause()
                    self.assertEqual(table.cursor_row, 1)
                    self.assertEqual(len(table.columns), 4)
                    self.assertLessEqual(table.virtual_size.width, width - 2)
                    self.assertGreater(table.size.height, 1)
                await pilot.press("backspace", "backspace")
                self.assertEqual(str(app.path), "/")
                await pilot.press("q")

    async def test_palette_refresh_preserves_selection(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "colors.toml"
            app = DiskSee(path)
            async with app.run_test() as pilot:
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
