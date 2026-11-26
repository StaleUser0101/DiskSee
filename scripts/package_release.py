"""Build the DiskSee Linux installer, wheel, sdist, and SHA256SUMS."""

import argparse
import gzip
import hashlib
import importlib.util
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
METADATA = ("README.md", "LICENSE", "THIRD_PARTY_NOTICES.md")
LINUX_FILES = (
    *METADATA, "install.sh", "uninstall.sh", "disksee.desktop", "scripts/user_install.py",
)
SOURCE_FILES = (*LINUX_FILES, "scripts/package_release.py", "pyproject.toml", "MANIFEST.in")
DOCUMENTATION_ASSETS = ("assets", "docs/screenshots")
ZIP_MINIMUM_EPOCH = 315532800


def copy_files(source, destination, names):
    for name in names:
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source / name, target)


def clean_source(destination):
    copy_files(ROOT, destination, SOURCE_FILES)
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "*.egg-info")
    for name in ("src", "tests", *DOCUMENTATION_ASSETS):
        shutil.copytree(ROOT / name, destination / name, ignore=ignore)


def compressed_tar(path, epoch):
    return gzip.GzipFile(filename="", mode="wb", fileobj=path, mtime=epoch)


def archive_info(name, mode, epoch, size=0):
    info = tarfile.TarInfo(name)
    info.mtime = epoch
    info.mode = 0o755 if mode & 0o111 else 0o644
    info.size = size
    return info


def linux_archive(bundle, destination, epoch):
    with destination.open("wb") as output, compressed_tar(output, epoch) as stream:
        with tarfile.open(fileobj=stream, mode="w") as archive:
            for file in sorted(bundle.rglob("*")):
                stat = file.stat()
                name = str(file.relative_to(bundle.parent))
                info = archive_info(name, stat.st_mode, epoch)
                if file.is_dir():
                    info.type = tarfile.DIRTYPE
                    info.mode = 0o755
                    archive.addfile(info)
                else:
                    info.size = stat.st_size
                    with file.open("rb") as content:
                        archive.addfile(info, content)


def normalize_sdist(source, destination, epoch):
    with tarfile.open(source) as original, destination.open("wb") as output:
        with compressed_tar(output, epoch) as stream, tarfile.open(fileobj=stream, mode="w") as archive:
            for member in sorted(original.getmembers(), key=lambda item: item.name):
                info = archive_info(member.name, member.mode, epoch, member.size)
                if member.isdir():
                    info.type = tarfile.DIRTYPE
                    info.mode = 0o755
                    archive.addfile(info)
                elif member.isfile():
                    with original.extractfile(member) as content:
                        archive.addfile(info, content)
                else:
                    raise ValueError(f"Unexpected source archive member: {member.name}")


def publish(artifacts, output):
    targets = [output / item.name for item in artifacts]
    for target in targets:
        if target.exists() or target.is_symlink():
            raise FileExistsError(f"Refusing to overwrite {target}. Choose a new output directory.")
    published = []
    try:
        for artifact, target in zip(artifacts, targets, strict=True):
            os.link(artifact, target)
            published.append((artifact, target))
    except OSError:
        for artifact, target in published:
            if target.exists() and target.samefile(artifact):
                target.unlink()
        raise


def build_release(output, version, epoch):
    output.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(prefix=".disksee-build-", dir=output) as temp:
        work = Path(temp)
        source = work / "source"
        built = work / "built"
        clean_source(source)
        env = dict(os.environ, SOURCE_DATE_EPOCH=str(epoch), PYTHONDONTWRITEBYTECODE="1")
        subprocess.run([sys.executable, "-m", "build", "--outdir", str(built), str(source)],
                       check=True, env=env)

        (wheel,) = built.glob("*.whl")
        (raw_sdist,) = built.glob("*.tar.gz")
        sdist = work / raw_sdist.name
        normalize_sdist(raw_sdist, sdist, epoch)

        bundle = work / f"disksee-{version}-linux"
        copy_files(source, bundle, LINUX_FILES)
        for name in DOCUMENTATION_ASSETS:
            shutil.copytree(source / name, bundle / name)
        shutil.copyfile(wheel, bundle / wheel.name)
        linux = work / f"{bundle.name}.tar.gz"
        linux_archive(bundle, linux, epoch)

        artifacts = sorted((linux, sdist, wheel), key=lambda item: item.name)
        checksums = work / "SHA256SUMS"
        with checksums.open("w", encoding="ascii") as sums:
            for item in artifacts:
                with item.open("rb") as data:
                    digest = hashlib.file_digest(data, "sha256").hexdigest()
                sums.write(f"{digest}  {item.name}\n")
        publish([*artifacts, checksums], output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "dist", help="Output directory (default: dist)")
    args = parser.parse_args()
    if sys.platform != "linux" or sys.version_info < (3, 11):
        parser.exit(1, "Building DiskSee's Linux archive requires Linux and Python 3.11 or newer.\n")
    if importlib.util.find_spec("build") is None:
        parser.exit(1, "Install the 'build' frontend in a build virtual environment with python -m pip install build.\n")

    import tomllib

    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    try:
        epoch = max(ZIP_MINIMUM_EPOCH, int(os.environ.get("SOURCE_DATE_EPOCH", ZIP_MINIMUM_EPOCH)))
        build_release(args.output.absolute(), version, epoch)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"DiskSee release build failed: {error}\n")
    print(f"Built release artifacts in {args.output.absolute()}.")


if __name__ == "__main__":
    main()
