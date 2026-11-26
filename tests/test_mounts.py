import tempfile
import unittest
from pathlib import Path

from disksee.mounts import Mount, StoragePolicyError, check_local_path, discover_mounts, excluded_storage_mounts


class MountDiscoveryTests(unittest.TestCase):
    def test_local_storage_requires_block_backing_and_keeps_useful_mounts(self):
        contents = r"""1 0 0:42 /@ / rw - btrfs /dev/mapper/disksee-fixture rw
2 1 0:42 /@ /mnt/root-copy rw - btrfs /dev/mapper/disksee-fixture rw
3 1 0:42 /@home /home rw master:1 - btrfs /dev/mapper/disksee-fixture rw
4 1 8:2 / /media/USB\040disk rw - exfat /dev/usb-fixture rw
5 1 0:7 / /mnt/share rw - nfs server:/export rw
6 1 0:8 / /mnt/cifs rw - cifs //server/share rw
7 1 0:9 / /dev rw - devtmpfs devtmpfs rw
8 1 0:10 / /proc rw - proc proc rw
9 1 0:11 / /sys rw - sysfs sysfs rw
10 9 0:20 / /dev/shm rw - tmpfs tmpfs rw
11 1 0:21 / /run rw - tmpfs tmpfs rw
12 1 0:22 / /cgroups rw - cgroup2 cgroup rw
13 1 8:2 / /mnt/overmounted rw - vfat /dev/usb-fixture rw
14 1 0:23 / /mnt/overmounted rw - tmpfs tmpfs rw
15 9 8:4 / /dev/private rw - ext4 /dev/boot-fixture rw
16 1 0:42 /@log /var/log rw - btrfs /dev/mapper/disksee-fixture rw
17 1 0:42 /@pkg /var/cache/pacman/pkg rw - btrfs /dev/mapper/disksee-fixture rw
18 1 0:50 / /mnt/ssh rw - fuse.sshfs host:/ rw
19 1 0:51 / /run/user/123/gvfs rw - fuse.gvfsd-fuse gvfsd-fuse rw
20 1 8:4 / /boot rw - vfat /dev/boot-fixture rw
21 1 179:1 / /mnt/SD\134card rw - vfat /dev/sd-fixture rw
22 1 0:99 / /mnt/fake-ext4 rw - ext4 none rw
23 1 43:1 / /mnt/remote-block rw - ext4 /dev/network-fixture rw
24 1 8:2 / /mnt/remote-fuse rw - fuse.rclone remote: rw
25 1 0:42 /@home/project /home/project rw - btrfs /dev/mapper/disksee-fixture rw
26 1 8:2 / /mnt/fuse-fat rw - fuseblk /dev/usb-fixture rw
27 5 8:4 / /mnt/share/local-bind rw - ext4 /dev/boot-fixture rw
malformed line
"""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            table = root / "mountinfo"
            table.write_text(contents, encoding="ascii")
            sysfs = root / "sys"
            block = sysfs / "dev" / "block"
            block.mkdir(parents=True)

            def device(number, location):
                target = sysfs / "devices" / location
                target.mkdir(parents=True)
                (block / number).symlink_to(target)
                return target

            disk = device("259:2", "pci/nvme/data")
            mapper = device("253:0", "virtual/block/dm-fixture")
            (mapper / "dm").mkdir()
            (mapper / "dm" / "name").write_text("disksee-fixture\n")
            (mapper / "slaves").mkdir()
            (mapper / "slaves" / disk.name).symlink_to(disk)
            device("8:2", "pci/usb/usb-fixture")
            device("8:4", "pci/nvme/boot-fixture")
            device("179:1", "platform/mmc/sd-fixture")
            device("43:1", "virtual/block/network-fixture")

            self.assertEqual(discover_mounts(table, sysfs), [
                Mount(Path("/"), "btrfs"),
                Mount(Path("/boot"), "vfat"),
                Mount(Path("/home"), "btrfs"),
                Mount(Path("/media/USB disk"), "exfat"),
                Mount(Path(r"/mnt/SD\card"), "vfat"),
                Mount(Path("/mnt/fuse-fat"), "fuseblk"),
            ])

            excluded = excluded_storage_mounts(table, sysfs)
            for path in ("/mnt/share/subdirectory", "/mnt/cifs", "/mnt/ssh", "/mnt/remote-block",
                         "/mnt/share/local-bind", "/mnt/share/../fuse-fat"):
                with self.subTest(path=path), self.assertRaisesRegex(StoragePolicyError, "Network"):
                    check_local_path(Path(path), excluded)
            for path in ("/home", "/boot", "/mnt/fuse-fat", "/dev/shm"):
                with self.subTest(path=path):
                    self.assertEqual(check_local_path(Path(path), excluded), Path(path))
