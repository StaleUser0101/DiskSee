"""Find mounted local block storage in the Linux mount namespace."""

import errno
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class Mount:
    path: Path
    filesystem: str


_SYSTEM_TREES = frozenset({"dev", "proc", "sys"})
_REMOTE_FILESYSTEMS = frozenset({"9p", "afs", "ceph", "cifs", "coda", "nfs", "nfs4", "smb3", "smbfs"})
_LOCAL_VIRTUAL_FILESYSTEMS = frozenset({
    "binfmt_misc", "bpf", "cgroup", "cgroup2", "configfs", "debugfs",
    "devpts", "devtmpfs", "efivarfs", "fusectl", "hugetlbfs", "mqueue", "nsfs",
    "overlay", "proc", "pstore", "ramfs", "resctrl", "rootfs", "securityfs",
    "selinuxfs", "sysfs", "tmpfs", "tracefs",
})
_ANONYMOUS_BLOCK_FILESYSTEMS = frozenset({"btrfs", "fuseblk", "bcachefs", "zfs"})
_MOUNTINFO = Path("/proc/self/mountinfo")
_SYSFS = Path("/sys")
_ESCAPE = re.compile(rb"\\([0-3][0-7]{2})")


class StoragePolicyError(OSError):
    """The selected path cannot be verified as local."""


def _decode(value: bytes) -> str:
    return os.fsdecode(_ESCAPE.sub(lambda match: bytes([int(match[1], 8)]), value))


def _read(path: Path) -> str:
    try:
        return path.read_text(errors="surrogateescape").strip()
    except OSError:
        return ""


def _children(path: Path) -> list[Path]:
    try:
        return list(path.iterdir())
    except OSError:
        return []


def _local_device(device: Path, seen: frozenset[Path] = frozenset()) -> bool:
    if device in seen or not device.is_dir() or any(part.startswith("session") for part in device.parts):
        return False  # iSCSI sessions may sit under physical SCSI controllers.
    if (device / "partition").is_file():
        return _local_device(device.parent, seen | {device})
    slaves = _children(device / "slaves")
    if slaves:
        return all(_local_device(slave.resolve(), seen | {device}) for slave in slaves)
    # Device mapper or RAID can lead to physical disks. Standalone virtual
    # devices (for example zram, loop, NBD and RBD) do not prove local backing.
    return "virtual" not in device.parts


def _block_source(source: str, devices: dict[str, Path]) -> Path | None:
    if not source.startswith("/dev/") or ".." in Path(source).parts:
        return None
    try:
        info = os.stat(source)
    except OSError:
        pass
    else:
        if stat.S_ISBLK(info.st_mode):
            return devices.get(f"{os.major(info.st_rdev)}:{os.minor(info.st_rdev)}")

    # The mount namespace may lack the device node even when sysfs exposes it.
    for device in devices.values():
        if source == f"/dev/{device.name}":
            return device
        if source.startswith("/dev/mapper/") and _read(device / "dm" / "name") == source.removeprefix("/dev/mapper/"):
            return device
    return None


def _mount_records(mountinfo: Path) -> list[tuple[Mount, str, str, str]]:
    by_path: dict[Path, tuple[Mount, str, str, str]] = {}
    for line in mountinfo.read_bytes().splitlines():
        before, _, after = line.partition(b" - ")
        fields, filesystem = before.split(), after.split()
        if len(fields) < 6 or len(filesystem) < 3:
            continue
        path = Path(_decode(fields[4]))
        if path.is_absolute():
            kind, source = map(_decode, filesystem[:2])
            by_path[path] = Mount(path, kind), _decode(fields[2]), _decode(fields[3]), source
    return list(by_path.values())


def _block_devices(sysfs: Path) -> tuple[dict[str, Path], list[frozenset[Path]]]:
    devices = {
        node.name: node.resolve()
        for node in _children(sysfs / "dev" / "block")
        if node.exists()
    }
    btrfs_groups = [
        frozenset(member.resolve() for member in _children(volume / "devices"))
        for volume in _children(sysfs / "fs" / "btrfs")
    ]
    return devices, btrfs_groups


def _backing_devices(
    kind: str, number: str, source: str,
    devices: dict[str, Path], btrfs_groups: list[frozenset[Path]],
) -> frozenset[Path]:
    if kind in _REMOTE_FILESYSTEMS or kind == "fuse" or kind.startswith("fuse."):
        return frozenset()
    device = devices.get(number)
    if device is None and kind in _ANONYMOUS_BLOCK_FILESYSTEMS:
        device = _block_source(source, devices)
    if device is None:
        return frozenset()
    if kind == "btrfs":
        for group in btrfs_groups:
            if device in group:
                return group
    return frozenset({device})


def excluded_storage_mounts(mountinfo: Path = _MOUNTINFO, sysfs: Path = _SYSFS) -> set[Path]:
    """Identify remote or unverified mounts without probing their mount points."""
    try:
        records = _mount_records(mountinfo)
    except OSError as error:
        raise StoragePolicyError(error.errno, "Cannot verify local storage") from error
    if not any(mount.path == Path("/") for mount, *_ in records):
        raise StoragePolicyError(errno.EIO, "Cannot verify local storage")
    devices, btrfs_groups = _block_devices(sysfs)
    return _excluded_mounts(records, devices, btrfs_groups)


def _excluded_mounts(
    records: list[tuple[Mount, str, str, str]],
    devices: dict[str, Path], btrfs_groups: list[frozenset[Path]],
) -> set[Path]:
    verified: dict[tuple[str, str, str], bool] = {}
    excluded: set[Path] = set()
    for mount, number, _root, source in records:
        kind = mount.filesystem
        if kind in _LOCAL_VIRTUAL_FILESYSTEMS:
            continue
        key = kind, number, source
        if key not in verified:
            backing = _backing_devices(kind, number, source, devices, btrfs_groups)
            verified[key] = bool(backing) and all(_local_device(member) for member in backing)
        if not verified[key]:
            excluded.add(mount.path)
    return excluded


def check_local_path(path: Path, excluded: set[Path]) -> Path:
    """Check each path prefix in traversal order, without resolving symlinks."""
    prefix = Path("/")
    for part in ("", *path.absolute().parts[1:]):
        prefix = prefix.parent if part == ".." else prefix / part
        if prefix in excluded:
            raise StoragePolicyError(errno.EOPNOTSUPP, "Network or unverified storage is not supported")
    return prefix


def discover_mounts(
    mountinfo: Path = _MOUNTINFO, sysfs: Path = _SYSFS,
) -> list[Mount]:
    """List proven local block mounts without querying mounted directory paths."""
    records = _mount_records(mountinfo)
    devices, btrfs_groups = _block_devices(sysfs)
    excluded = _excluded_mounts(records, devices, btrfs_groups)

    mounts: list[Mount] = []
    roots: dict[tuple[str, frozenset[Path]], set[Path]] = {}
    system_volume = None
    for mount, number, root, source in sorted(
        records, key=lambda item: (len(item[0].path.parts), item[0].path),
    ):
        tree = mount.path.parts[1:2]
        if tree and tree[0] in _SYSTEM_TREES:
            continue
        if mount.path in excluded or any(parent in excluded for parent in mount.path.parents):
            continue
        kind = mount.filesystem
        backing = _backing_devices(kind, number, source, devices, btrfs_groups)
        if not backing or not all(_local_device(member) for member in backing):
            continue

        volume = kind, backing
        previous_roots = roots.setdefault(volume, set())
        mount_root = Path(root)
        if mount.path == Path("/"):
            system_volume = volume
        if kind == "btrfs" and volume == system_volume and tree == ("var",):
            continue
        if mount_root in previous_roots or (
            mount.path != Path("/home") and any(parent in previous_roots for parent in mount_root.parents)
        ):
            continue
        previous_roots.add(mount_root)
        mounts.append(mount)
    return sorted(mounts, key=lambda mount: mount.path)
