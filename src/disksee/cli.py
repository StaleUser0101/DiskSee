"""DiskSee's command-line entry point."""

from argparse import ArgumentParser
from importlib.metadata import version
from pathlib import Path


def main() -> None:
    parser = ArgumentParser(
        prog="disksee",
        description="Explore allocated disk usage on Linux.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {version('disksee')}")
    parser.add_argument("directory", nargs="?", type=Path, help="Directory to scan (default: your home directory)")
    arguments = parser.parse_args()
    from .app import DiskSee

    DiskSee(path=arguments.directory).run()
