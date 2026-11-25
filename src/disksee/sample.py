"""Fixture data for the interface preview."""

from dataclasses import dataclass
from pathlib import PurePosixPath

GIB = 1024 ** 3
MIB = 1024 ** 2
TOTAL = 953 * GIB
USED = 618 * GIB
ROOT = PurePosixPath("/")
HOME = ROOT / "home"


@dataclass(frozen=True)
class Entry:
    name: str
    size: int
    children: tuple["Entry", ...] | None = None


ENTRIES = (
    Entry("Projects", 92 * GIB, (
        Entry("workbench", 61 * GIB, (Entry("workspace.img", 61 * GIB),)),
        Entry("archive.tar.zst", 31 * GIB),
    )),
    Entry("Videos", 74 * GIB, (Entry("recordings.tar", 74 * GIB),)),
    Entry("Downloads", 39 * GIB, (Entry("offline-media.tar", 39 * GIB),)),
    Entry(".cache", 22 * GIB, (Entry("packages.tar", 22 * GIB),)),
    Entry("Pictures", 16 * GIB, (Entry("photo-library.tar", 16 * GIB),)),
    Entry("Music", 8 * GIB, (Entry("music-library.tar", 8 * GIB),)),
    Entry("Documents", 3 * GIB, (Entry("documents.tar", 3 * GIB),)),
    Entry("system-backup.tar.zst", 1500 * MIB),
    Entry("notes.txt", 12 * 1024),
)
HOME_ENTRY = Entry("home", sum(entry.size for entry in ENTRIES), ENTRIES)
ROOT_ENTRIES = (HOME_ENTRY, Entry("system.img", USED - HOME_ENTRY.size))
