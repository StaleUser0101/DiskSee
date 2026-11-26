"""Find mounted local block storage in the Linux mount namespace."""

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
_REMOTE_FILESYSTEMS = frozenset({"9p", "afs", "ceph", "cifs", "nfs", "nfs4", "smb3", "smbfs"})
_ESCAPE = re.compile(rb"\\([0-3][0-7]{2})")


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
    if not source.startswith("/dev/"):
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


def discover_mounts(
    mountinfo: Path = Path("/proc/self/mountinfo"), sysfs: Path = Path("/sys"),
) -> list[Mount]:
    """List proven local block mounts without querying mounted directory paths."""
    table = mountinfo.read_bytes()
    devices = {
        node.name: node.resolve()
        for node in _children(sysfs / "dev" / "block")
        if node.exists()
    }
    btrfs_groups = [
        frozenset(member.resolve() for member in _children(volume / "devices"))
        for volume in _children(sysfs / "fs" / "btrfs")
    ]
    by_path: dict[Path, tuple[Mount, str, str, str]] = {}
    for line in table.splitlines():
        before, _, after = line.partition(b" - ")
        fields, filesystem = before.split(), after.split()
        if len(fields) < 6 or len(filesystem) < 3:
            continue
        path = Path(_decode(fields[4]))
        if path.is_absolute():
            kind, source = map(_decode, filesystem[:2])
            by_path[path] = Mount(path, kind), _decode(fields[2]), _decode(fields[3]), source

    mounts: list[Mount] = []
    roots: dict[tuple[str, frozenset[Path]], set[Path]] = {}
    system_volume = None
    for mount, number, root, source in sorted(
        by_path.values(), key=lambda item: (len(item[0].path.parts), item[0].path),
    ):
        tree = mount.path.parts[1:2]
        if tree and tree[0] in _SYSTEM_TREES:
            continue
        kind = mount.filesystem
        if kind in _REMOTE_FILESYSTEMS or kind.startswith("fuse."):
            continue
        device = devices.get(number)
        if device is None and kind in {"btrfs", "fuseblk", "bcachefs", "zfs"}:
            device = _block_source(source, devices)
        if device is None:
            continue
        members = next((group for group in btrfs_groups if device in group), None) if kind == "btrfs" else None
        backing = members or frozenset({device})
        if not all(_local_device(member) for member in backing):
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
