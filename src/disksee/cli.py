"""DiskSee's command-line entry point."""

from argparse import ArgumentParser
from importlib.metadata import version
from pathlib import Path

from .mounts import StoragePolicyError, check_local_path, excluded_storage_mounts


def main() -> None:
    parser = ArgumentParser(
        prog="disksee",
        description="Explore allocated disk usage on Linux.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {version('disksee')}")
    parser.add_argument("directory", nargs="?", type=Path, help="Directory to scan (default: your home directory)")
    arguments = parser.parse_args()
    path = arguments.directory if arguments.directory is not None else Path.home()
    try:
        check_local_path(path, excluded_storage_mounts())
    except StoragePolicyError as error:
        parser.error(f"{error.strerror}: {str(path)!r}")
    from .app import DiskSee

    DiskSee(path=path).run()
