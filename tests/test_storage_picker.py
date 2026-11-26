import asyncio
import tempfile
import unittest
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

from textual.widgets import DataTable, Static

from disksee.app import DiskSee
from disksee.mounts import Mount
from disksee.storage_picker import StoragePicker


async def wait_until(pilot, ready):
    async with asyncio.timeout(3):
        while not ready():
            await pilot.pause(0.025)


class StoragePickerTests(unittest.IsolatedAsyncioTestCase):
    async def test_reopens_and_selects_with_keyboard_and_mouse(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first, second = root / "local", root / "removable"
            for mount in (first, second):
                mount.mkdir()
            (second / "payload").touch()
            mounts = [Mount(first, "ext4"), Mount(second, "exfat")]
            stats = SimpleNamespace(f_frsize=1024, f_blocks=256, f_bfree=192, f_bavail=180)
            app = DiskSee(path=root, theme_path=root / "colors.toml")

            with (
                patch("disksee.storage_picker.discover_mounts", side_effect=[mounts, mounts, mounts]) as discover,
                patch("disksee.storage_picker.os.statvfs", return_value=stats),
            ):
                async with app.run_test(size=(80, 24)) as pilot:
                    await wait_until(pilot, lambda: app.scan_stop is None)
                    self.assertIn("D Drives", app.query_one("#shortcuts", Static).content.plain)
                    await pilot.press("d")
                    picker = app.screen
                    self.assertIsInstance(picker, StoragePicker)
                    await wait_until(pilot, lambda: len(picker.capacities) == 2)
                    self.assertEqual(picker.query_one("#storage-dialog").region.height, 7)
                    self.assertEqual(picker.query_one("#storage-title", Static).content, f"{app.drive_icon} Drives")
                    help_text = picker.query_one("#storage-help", Static).content
                    self.assertEqual(help_text.spans[0].style, f"bold {app.current_theme.accent}")
                    table = picker.query_one(DataTable)
                    self.assertEqual(table.get_row_at(1)[1].plain, "exfat")
                    self.assertEqual(table.get_row_at(1)[2].strip(), "256 KiB")
                    self.assertEqual(table.get_row_at(1)[3].strip(), "25%")
                    await pilot.press("escape")
                    self.assertEqual(app.path, root)

                    await pilot.press("d")
                    picker = app.screen
                    await wait_until(pilot, lambda: len(picker.capacities) == 2)
                    await pilot.press("down", "enter")
                    await wait_until(pilot, lambda: app.path == second and app.scan_stop is None)
                    self.assertEqual([entry.path.name for entry in app.entries], ["payload"])

                    await pilot.press("d")
                    picker = app.screen
                    await wait_until(pilot, lambda: len(picker.capacities) == 2)
                    await pilot.resize_terminal(32, 10)
                    await pilot.pause()
                    table = picker.query_one(DataTable)
                    dialog = picker.query_one("#storage-dialog")
                    self.assertLessEqual(dialog.region.right, 32)
                    self.assertLessEqual(dialog.region.bottom, 10)
                    self.assertLessEqual(table.virtual_size.width, table.size.width)
                    await pilot.click("#storage-mounts", offset=(0, 1))
                    await wait_until(pilot, lambda: app.path == first and app.scan_stop is None)
                    self.assertEqual(discover.call_count, 3)

    async def test_blocked_and_disconnected_storage_leave_picker_responsive(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            slow, disconnected, local = (root / name for name in ("slow", "missing", "local"))
            local.mkdir()
            mounts = [Mount(slow, "vfat"), Mount(disconnected, "exfat"), Mount(local, "ext4")]
            release = Event()
            stats = SimpleNamespace(f_frsize=1024, f_blocks=64, f_bfree=32, f_bavail=30)

            def probe(path):
                if path == slow:
                    release.wait()
                if path != local:
                    raise OSError("Storage disconnected")
                return stats

            app = DiskSee(path=root, theme_path=root / "colors.toml")
            try:
                with (
                    patch("disksee.storage_picker.discover_mounts", return_value=mounts),
                    patch("disksee.storage_picker.os.statvfs", side_effect=probe),
                ):
                    async with app.run_test(size=(32, 10)) as pilot:
                        await wait_until(pilot, lambda: app.scan_stop is None)
                        await pilot.press("d")
                        picker = app.screen
                        await wait_until(pilot, lambda: len(picker.capacities) == 2)
                        self.assertNotIn(mounts[0], picker.capacities)
                        self.assertIsNone(picker.capacities[mounts[1]])
                        self.assertIsNotNone(picker.capacities[mounts[2]])
                        await pilot.press("down")
                        await pilot.press("enter")
                        self.assertIs(app.screen, picker)
                        self.assertEqual(picker.query_one("#storage-help", Static).content.plain, "Drive unavailable")
                        await pilot.press("down", "enter")
                        await wait_until(pilot, lambda: app.path == local and app.scan_stop is None)
            finally:
                release.set()

    async def test_unreadable_mount_table_can_be_dismissed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            app = DiskSee(path=root, theme_path=root / "colors.toml")
            with patch("disksee.storage_picker.discover_mounts", side_effect=OSError):
                async with app.run_test(size=(32, 10)) as pilot:
                    await wait_until(pilot, lambda: app.scan_stop is None)
                    await pilot.press("d")
                    picker = app.screen
                    self.assertEqual(picker.query_one(DataTable).row_count, 0)
                    self.assertIn("Cannot read", picker.query_one("#storage-help", Static).content.plain)
                    await pilot.press("escape")
                    self.assertEqual(app.path, root)
                    self.assertIs(app.screen, app.default_screen)
