import errno
import os
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from disksee.mounts import StoragePolicyError
from disksee.scanner import Capacity, ScanProgress, Usage, scan


def usage_of(path):
    info = path.lstat()
    return Usage(info.st_blocks * 512, info.st_size)


class ScannerTests(unittest.TestCase):
    def test_remote_root_and_nested_mount_are_rejected_before_io(self):
        blocked = self.root / "blocked"
        errors = []
        with (
            patch("disksee.scanner.excluded_storage_mounts", return_value={blocked}),
            patch("disksee.scanner._open_root") as open_root,
        ):
            result = scan(blocked / "subdir", on_error=lambda _path, error: errors.append(error))
        open_root.assert_not_called()
        self.assertIsInstance(errors[0], StoragePolicyError)
        self.assertEqual(result.progress, ScanProgress(0, 1, 0))

        class RemoteEntry:
            name = blocked.name

            def stat(self, **_kwargs):
                raise AssertionError("Remote mount must be skipped before stat")

        def entries(_fd):
            yield RemoteEntry()

        with (
            patch("disksee.scanner.excluded_storage_mounts", return_value={blocked}),
            patch("disksee.scanner._entries", side_effect=entries),
        ):
            result = scan(self.root, one_filesystem=False)
        self.assertEqual(result.progress, ScanProgress(1, 0, 1))

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "scan"
        self.root.mkdir()

    def test_recursive_sizes_include_hidden_entries_and_sparse_files(self):
        hidden = self.root / ".hidden"
        hidden.mkdir()
        sparse = hidden / "sparse"
        with sparse.open("wb") as file:
            file.seek(8 * 1024 * 1024)
            file.write(b"x")
        regular = self.root / ".visible-to-scan"
        regular.write_bytes(b"hello")
        empty = self.root / "empty"
        empty.mkdir()
        fifo = self.root / "fifo"
        os.mkfifo(fifo)
        entries = []

        result = scan(self.root, on_entry=entries.append)

        self.assertEqual(result.usage, sum(
            map(usage_of, (self.root, hidden, sparse, regular, empty, fifo)), Usage(),
        ))
        self.assertEqual(result.progress, ScanProgress(5, 0, 0))
        self.assertEqual(result.item_count, 5)
        self.assertFalse(result.cancelled)
        by_path = {entry.path: entry for entry in entries}
        self.assertTrue(by_path[hidden].is_directory)
        self.assertEqual(by_path[hidden].usage, usage_of(hidden) + usage_of(sparse))
        self.assertEqual(by_path[hidden].item_count, 1)
        self.assertEqual(by_path[empty].item_count, 0)
        self.assertEqual(by_path[sparse].item_count, 0)
        self.assertEqual(by_path[empty].usage, usage_of(empty))
        self.assertEqual(by_path[sparse].usage.apparent_bytes, 8 * 1024 * 1024 + 1)
        self.assertEqual(by_path[sparse].usage.allocated_bytes, sparse.stat().st_blocks * 512)
        self.assertLess(entries.index(by_path[sparse]), entries.index(by_path[hidden]))
        self.assertNotIn(self.root, by_path)

    def test_capacity_uses_fragment_size_and_distinguishes_reserved_blocks(self):
        fd_stat = SimpleNamespace(
            f_frsize=1024, f_bsize=4096, f_blocks=100, f_bfree=30, f_bavail=25,
        )
        with patch("disksee.scanner.os.fstatvfs", return_value=fd_stat):
            self.assertEqual(scan(self.root).capacity, Capacity(102400, 71680, 25600))

        actual = self.root.stat()
        self.assertEqual(scan(self.root).usage, Usage(actual.st_blocks * 512, actual.st_size))
        live = scan(self.root).capacity
        self.assertGreater(live.total_bytes, 0)
        self.assertLessEqual(live.available_bytes, live.total_bytes - live.used_bytes)

    def test_hard_links_are_counted_once_across_directories(self):
        first_dir = self.root / "first"
        second_dir = self.root / "second"
        first_dir.mkdir()
        second_dir.mkdir()
        original = first_dir / "original"
        original.write_bytes(b"data")
        alias = second_dir / "alias"
        os.link(original, alias)
        entries = []

        result = scan(self.root, on_entry=entries.append)

        expected = usage_of(self.root) + usage_of(first_dir) + usage_of(second_dir) + usage_of(original)
        self.assertEqual(result.usage, expected)
        self.assertEqual(result.item_count, 4)
        self.assertEqual([entry.item_count for entry in entries if entry.is_directory], [1, 1])
        self.assertCountEqual(
            [entry.usage for entry in entries if not entry.is_directory],
            [Usage(), usage_of(original)],
        )

    def test_symlinks_are_accounted_without_following_targets(self):
        outside = self.root.parent / "outside"
        outside.mkdir()
        (outside / "payload").write_bytes(b"target")
        links = [self.root / name for name in ("outside", "loop", "dangling")]
        for link, target in zip(links, (outside, self.root, self.root / "missing")):
            link.symlink_to(target)
        entries = []

        result = scan(self.root, on_entry=entries.append)

        self.assertEqual(result.usage, sum(map(usage_of, links), usage_of(self.root)))
        self.assertCountEqual([entry.path for entry in entries], links)
        self.assertTrue(all(not entry.is_directory for entry in entries))
        for selected in (links[0], links[1] / "anything", str(links[0]) + "/"):
            with self.subTest(selected=selected):
                rejected = scan(selected)
                self.assertEqual(rejected.usage, Usage())
                self.assertIsNone(rejected.capacity)
                self.assertEqual(rejected.progress.errors, 1)

    def test_cross_device_entry_is_excluded_by_default(self):
        foreign = self.root / "foreign"
        foreign.write_bytes(b"other filesystem")
        real_scandir = os.scandir
        info = foreign.stat()

        class ForeignEntry:
            name = foreign.name

            def stat(self, *, follow_symlinks):
                if follow_symlinks:
                    raise AssertionError("scan attempted to follow symlinks")
                return SimpleNamespace(
                    st_dev=info.st_dev + 1, st_ino=info.st_ino, st_mode=info.st_mode,
                    st_blocks=info.st_blocks, st_size=info.st_size, st_nlink=info.st_nlink,
                )

        @contextmanager
        def foreign_scandir(fd):
            with real_scandir(fd) as entries:
                yield (ForeignEntry() if entry.name == foreign.name else entry for entry in entries)

        with patch("disksee.scanner.os.scandir", side_effect=foreign_scandir):
            limited = scan(self.root)
            full = scan(self.root, one_filesystem=False)

        self.assertEqual(limited.usage, usage_of(self.root))
        self.assertEqual(limited.progress.skipped_filesystems, 1)
        self.assertEqual(limited.item_count, 0)
        self.assertEqual(full.usage, usage_of(self.root) + usage_of(foreign))
        self.assertEqual(full.progress.skipped_filesystems, 0)
        self.assertEqual(full.item_count, 1)

    def test_permission_error_and_disappearing_file_do_not_stop_scan(self):
        blocked = self.root / "blocked"
        blocked.mkdir()
        (blocked / "unseen").write_bytes(b"data")
        gone = self.root / "gone"
        gone.touch()
        kept = self.root / "kept"
        kept.write_bytes(b"kept")
        real_open = os.open
        real_scandir = os.scandir
        errors = []
        expected = usage_of(self.root) + usage_of(blocked) + usage_of(kept)

        def open_directory(name, flags, *, dir_fd=None):
            if name == blocked.name and flags & os.O_DIRECTORY:
                raise PermissionError(errno.EACCES, "denied")
            return real_open(name, flags, dir_fd=dir_fd)

        @contextmanager
        def scandir_with_removal(fd):
            with real_scandir(fd) as entries:
                def remove_during_iteration():
                    for entry in entries:
                        if entry.name == gone.name:
                            gone.unlink()
                        yield entry
                yield remove_during_iteration()

        with (
            patch("disksee.scanner.os.open", side_effect=open_directory),
            patch("disksee.scanner.os.scandir", side_effect=scandir_with_removal),
        ):
            result = scan(self.root, on_error=lambda path, error: errors.append((path, error.errno)))

        self.assertCountEqual(errors, [(blocked, errno.EACCES), (gone, errno.ENOENT)])
        self.assertEqual(result.progress, ScanProgress(3, 2, 0))
        self.assertEqual(result.usage, expected)

    def test_directory_replaced_with_symlink_is_not_traversed(self):
        directory = self.root / "directory"
        directory.mkdir()
        outside = self.root.parent / "outside"
        outside.mkdir()
        (outside / "unseen").write_bytes(b"outside")
        real_open = os.open

        def replace_directory(name, flags, *, dir_fd=None):
            if name == directory.name:
                directory.rmdir()
                directory.symlink_to(outside)
            return real_open(name, flags, dir_fd=dir_fd)

        with patch("disksee.scanner.os.open", side_effect=replace_directory):
            result = scan(self.root)

        self.assertEqual(result.progress, ScanProgress(1, 1, 0))

    def test_iterator_and_capacity_errors_are_reported_independently(self):
        with (
            patch("disksee.scanner.excluded_storage_mounts", return_value=set()),
            patch("disksee.scanner.os.scandir", side_effect=OSError(errno.EIO, "read failed")),
            patch("disksee.scanner.os.fstatvfs", side_effect=OSError(errno.ENOSYS, "unavailable")),
        ):
            result = scan(self.root)

        self.assertEqual(result.progress, ScanProgress(0, 2, 0))
        self.assertEqual(result.usage, usage_of(self.root))
        self.assertIsNone(result.capacity)

    def test_progress_and_cancellation_include_open_directory_subtotals(self):
        child = self.root / "child"
        child.mkdir()
        payload = child / "payload"
        payload.write_bytes(b"partial")
        snapshots = []
        entries = []
        result = scan(
            self.root, on_progress=snapshots.append, on_entry=entries.append,
            should_cancel=lambda: bool(entries), progress_interval=1,
        )

        self.assertTrue(result.cancelled)
        self.assertEqual(result.item_count, 2)
        self.assertEqual([entry.path for entry in entries], [payload])
        self.assertEqual(result.usage, usage_of(self.root) + usage_of(child) + usage_of(payload))
        self.assertEqual([progress.entries_seen for progress in snapshots], [0, 1, 2, 2])
        self.assertEqual(result.progress, snapshots[-1])

    def test_cancellation_before_open_and_invalid_interval(self):
        with patch("disksee.scanner.os.open") as open_directory:
            result = scan(self.root, should_cancel=lambda: True)
            open_directory.assert_not_called()
        self.assertTrue(result.cancelled)
        self.assertEqual(result.usage, Usage())
        self.assertIsNone(result.capacity)
        with self.assertRaises(ValueError):
            scan(self.root, progress_interval=0)

    def test_callback_exception_closes_open_directories(self):
        child = self.root / "child"
        child.mkdir()
        (child / "payload").touch()

        def stop(_entry):
            raise RuntimeError("callback failed")

        before = set(os.listdir("/proc/self/fd"))
        with self.assertRaisesRegex(RuntimeError, "callback failed"):
            scan(self.root, on_entry=stop)
        self.assertEqual(set(os.listdir("/proc/self/fd")), before)
