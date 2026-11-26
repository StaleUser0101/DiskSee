"""Read-only Linux filesystem accounting, independent of the interface."""

import errno
import os
import stat
from collections.abc import Callable, Generator
from dataclasses import dataclass
from pathlib import Path

from .mounts import check_local_path, excluded_storage_mounts


@dataclass(frozen=True, slots=True)
class Usage:
    allocated_bytes: int = 0
    apparent_bytes: int = 0

    @classmethod
    def from_stat(cls, info: os.stat_result) -> "Usage":
        return cls(info.st_blocks * 512, info.st_size)

    def __add__(self, other: "Usage") -> "Usage":
        return Usage(
            self.allocated_bytes + other.allocated_bytes,
            self.apparent_bytes + other.apparent_bytes,
        )


@dataclass(frozen=True, slots=True)
class Capacity:
    total_bytes: int
    used_bytes: int
    available_bytes: int

    @classmethod
    def from_statvfs(cls, info: os.statvfs_result) -> "Capacity":
        unit = info.f_frsize or info.f_bsize
        return cls(
            info.f_blocks * unit,
            (info.f_blocks - info.f_bfree) * unit,
            info.f_bavail * unit,
        )


@dataclass(frozen=True, slots=True)
class ScanEntry:
    path: Path
    is_directory: bool
    usage: Usage
    item_count: int = 0


@dataclass(frozen=True, slots=True)
class ScanProgress:
    entries_seen: int
    errors: int
    skipped_filesystems: int


@dataclass(frozen=True, slots=True)
class ScanResult:
    root: Path
    usage: Usage
    capacity: Capacity | None
    progress: ScanProgress
    cancelled: bool
    item_count: int = 0


@dataclass(slots=True)
class _Directory:
    path: Path
    fd: int
    identity: tuple[int, int]
    entries: Generator[os.DirEntry[str], None, None]
    usage: Usage
    item_count: int = 0

    def close(self) -> None:
        try:
            self.entries.close()
        finally:
            os.close(self.fd)


_DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_PARENT_FLAGS = os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW


def _identity(info: os.stat_result) -> tuple[int, int]:
    return info.st_dev, info.st_ino


def _open_root(path: Path) -> int:
    # O_PATH lets us cross search-only ancestors without following symlinks.
    parts = path.parts[1:] if path.anchor else path.parts
    parent_fd = os.open(path.anchor or ".", _PARENT_FLAGS)
    try:
        for part in parts[:-1]:
            next_fd = os.open(part, _PARENT_FLAGS, dir_fd=parent_fd)
            os.close(parent_fd)
            parent_fd = next_fd
        return os.open(parts[-1] if parts else ".", _DIRECTORY_FLAGS, dir_fd=parent_fd)
    finally:
        os.close(parent_fd)


def _entries(fd: int) -> Generator[os.DirEntry[str], None, None]:
    with os.scandir(fd) as entries:
        yield from entries


def _directory(path: Path, fd: int, expected: os.stat_result | None = None) -> _Directory:
    try:
        info = os.fstat(fd)
        if expected is not None and _identity(info) != _identity(expected):
            raise OSError(errno.ESTALE, "Directory changed during scan")
        return _Directory(path, fd, _identity(info), _entries(fd), Usage.from_stat(info))
    except BaseException:
        os.close(fd)
        raise


def scan(
    path: str | os.PathLike[str],
    *,
    one_filesystem: bool = True,
    on_entry: Callable[[ScanEntry], None] | None = None,
    on_progress: Callable[[ScanProgress], None] | None = None,
    on_error: Callable[[Path, OSError], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
    progress_interval: int = 256,
) -> ScanResult:
    """Scan a directory and return its accounted usage and filesystem capacity.

    Sizes include directory metadata and symlink inodes, using st_size and
    st_blocks independently. Hard links are charged to the first name seen.
    Mounts on a different device are skipped by default.
    Item counts include accounted descendants, excluding the directory itself.
    Each hard-linked name counts as an item even when its size is charged elsewhere.

    Callbacks run synchronously. Entry callbacks stream files and postorder
    directory totals, excluding the root. Unreadable directories with known
    metadata contribute their own size. Progress is reported at the start,
    after each batch of examined entries, and when the scan ends. Cancellation
    returns partial totals, including those of directories still on the stack,
    and emits no further entry callbacks after it is observed.
    """
    if progress_interval < 1:
        raise ValueError("progress_interval must be positive")

    root = Path(path)
    stack: list[_Directory] = []
    ancestors: set[tuple[int, int]] = set()
    hard_links: set[tuple[int, int]] = set()
    entries_seen = errors = skipped_filesystems = 0
    item_count = 0
    capacity = None
    usage = Usage()

    def progress() -> ScanProgress:
        return ScanProgress(entries_seen, errors, skipped_filesystems)

    def report_error(failed_path: Path, error: OSError) -> None:
        nonlocal errors
        errors += 1
        if on_error is not None:
            on_error(failed_path, error)

    def finish_entry(
        entry_path: Path, is_directory: bool, entry_usage: Usage, descendants: int = 0,
    ) -> None:
        stack[-1].usage += entry_usage
        stack[-1].item_count += descendants + 1
        if on_entry is not None:
            on_entry(ScanEntry(entry_path, is_directory, entry_usage, descendants))

    if on_progress is not None:
        on_progress(progress())
    cancelled = should_cancel is not None and should_cancel()
    excluded: set[Path] = set()

    try:
        if not cancelled:
            try:
                mounts = excluded_storage_mounts()
                absolute_root = check_local_path(root, mounts)
                excluded = {
                    root / mount.relative_to(absolute_root)
                    for mount in mounts if mount.is_relative_to(absolute_root)
                }
                directory = _directory(root, _open_root(root))
            except OSError as error:
                report_error(root, error)
            else:
                stack.append(directory)
                ancestors.add(directory.identity)
                root_device = directory.identity[0]
                try:
                    capacity = Capacity.from_statvfs(os.fstatvfs(directory.fd))
                except OSError as error:
                    report_error(root, error)

        while stack:
            if should_cancel is not None and should_cancel():
                cancelled = True
                # Open frames hold disjoint subtotals until they are closed.
                for directory in stack:
                    usage += directory.usage
                    item_count += directory.item_count
                item_count += len(stack) - 1
                break

            directory = stack[-1]
            try:
                entry = next(directory.entries, None)
            except OSError as error:
                report_error(directory.path, error)
                entry = None

            if entry is None:
                stack.pop()
                ancestors.remove(directory.identity)
                directory.close()
                if stack:
                    finish_entry(directory.path, True, directory.usage, directory.item_count)
                else:
                    usage = directory.usage
                    item_count = directory.item_count
                continue

            entries_seen += 1
            entry_path = directory.path / entry.name
            if excluded and entry_path in excluded:
                skipped_filesystems += 1
                if on_progress is not None and entries_seen % progress_interval == 0:
                    on_progress(progress())
                continue
            try:
                info = entry.stat(follow_symlinks=False)
            except OSError as error:
                report_error(entry_path, error)
            else:
                if one_filesystem and info.st_dev != root_device:
                    skipped_filesystems += 1
                elif stat.S_ISDIR(info.st_mode):
                    if _identity(info) in ancestors:
                        report_error(entry_path, OSError(errno.ELOOP, "Directory already on the scan stack"))
                    else:
                        try:
                            fd = os.open(entry.name, _DIRECTORY_FLAGS, dir_fd=directory.fd)
                            child = _directory(entry_path, fd, info)
                        except OSError as error:
                            report_error(entry_path, error)
                            finish_entry(entry_path, True, Usage.from_stat(info))
                        else:
                            stack.append(child)
                            ancestors.add(child.identity)
                else:
                    entry_usage = Usage.from_stat(info)
                    if info.st_nlink > 1:
                        identity = _identity(info)
                        if identity in hard_links:
                            entry_usage = Usage()
                        hard_links.add(identity)
                    finish_entry(entry_path, False, entry_usage)

            if on_progress is not None and entries_seen % progress_interval == 0:
                on_progress(progress())
    finally:
        while stack:
            stack.pop().close()

    final_progress = progress()
    if on_progress is not None:
        on_progress(final_progress)
    return ScanResult(root, usage, capacity, final_progress, cancelled, item_count)
