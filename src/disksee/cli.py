"""DiskSee's initial command-line entry point."""

from argparse import ArgumentParser
from importlib.metadata import version


def main() -> None:
    parser = ArgumentParser(
        prog="disksee",
        description="Preview DiskSee with sample disk usage data.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {version('disksee')}")
    parser.parse_args()
    from .app import DiskSee

    DiskSee().run()
