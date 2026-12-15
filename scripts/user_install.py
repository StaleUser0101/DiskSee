"""Manage DiskSee's per-user virtual environment and launchers."""

import argparse
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path


OWNER = b"DiskSee per-user installation v1\n"
MARKER = ".disksee-owner"
RELEASE_NAME = re.compile(r"release-[a-z0-9_]{8}")
LICENSE_FILES = ("LICENSE", "THIRD_PARTY_NOTICES.md")


class InstallError(Exception):
    pass


def present(path):
    return path.exists() or path.is_symlink()


def owned(path):
    marker = path / MARKER
    return (
        not path.is_symlink() and path.is_dir()
        and not marker.is_symlink() and marker.is_file() and marker.read_bytes() == OWNER
    )


def install_paths():
    home = Path.home()
    if not home.is_absolute():
        raise InstallError("HOME must be an absolute path.")
    data = Path(os.environ.get("XDG_DATA_HOME", ""))
    if not data.is_absolute():
        data = home / ".local" / "share"
    local = home / ".local"
    app = data / "disksee"
    current = app / "current"
    links = {
        local / "bin" / "disksee": current / "venv" / "bin" / "disksee",
        data / "applications" / "disksee.desktop": current / "share" / "disksee.desktop",
        data / "icons" / "hicolor" / "512x512" / "apps" / "disksee.png": current / "share" / "disksee.png",
    }
    return local, app, links


@contextmanager
def install_lock(local):
    import fcntl

    # A directory lock survives app removal and leaves no installer lock file.
    fd = os.open(local, os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise InstallError("Another DiskSee installation or removal is in progress.") from error
        yield
    finally:
        os.close(fd)


def linked_to(path, target):
    return path.is_symlink() and path.readlink() == target


def active_release(app):
    current = app / "current"
    if not present(current):
        return None
    if current.is_symlink():
        target = current.readlink()
        if RELEASE_NAME.fullmatch(str(target)) and owned(app / target):
            return app / target
    raise InstallError(f"Unrecognized current installation at {current}. It was left untouched.")


def switch_current(current, release, staging):
    switch = staging / ".switch"
    switch.symlink_to(release.name)
    switch.replace(current)


def check_release_mounts(release):
    # A bind mount inside the managed directory may contain unrelated data.
    resolved = release.resolve()
    for line in Path("/proc/self/mountinfo").read_bytes().splitlines():
        fields = line.split()
        if len(fields) > 4:
            raw_path = re.sub(rb"\\([0-3][0-7]{2})", lambda match: bytes([int(match[1], 8)]), fields[4])
            if Path(os.fsdecode(raw_path)).is_relative_to(resolved):
                raise InstallError(f"Refusing to remove mounted data under {release}.")


def remove_release(release):
    check_release_mounts(release)
    shutil.rmtree(release)


def managed_releases(app):
    return [entry for entry in app.iterdir() if RELEASE_NAME.fullmatch(entry.name) and owned(entry)]


def clean_releases(app, keep=None):
    for entry in managed_releases(app):
        if entry != keep:
            remove_release(entry)


def remove_empty_app(app):
    if set(app.iterdir()) == {app / MARKER}:
        (app / MARKER).unlink()
        app.rmdir()
        return True
    return False


def pip_env():
    env = {key: value for key, value in os.environ.items() if not key.startswith("PIP_")}
    env["PIP_CONFIG_FILE"] = os.devnull
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def copy_project(source, destination):
    for name in ("pyproject.toml", "README.md", *LICENSE_FILES):
        shutil.copyfile(source / name, destination / name)
    shutil.copytree(source / "src" / "disksee", destination / "src" / "disksee",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))


def install_package(source, release):
    wheels = sorted(source.glob("disksee-*.whl"))
    if len(wheels) > 1:
        raise InstallError("Multiple DiskSee wheels found. Use an extracted release archive or a source checkout.")
    if not wheels and not (source / "pyproject.toml").is_file():
        raise InstallError("DiskSee package files are missing. Extract the complete Linux archive or use a source checkout.")
    for module in ("venv", "ensurepip"):
        if importlib.util.find_spec(module) is None:
            raise InstallError(
                "Python's venv and ensurepip are required. On Debian or Ubuntu install python3-venv "
                "through your package manager. On Arch or Omarchy, use the distribution's Python package."
            )
    venv = release / "venv"
    try:
        subprocess.run([sys.executable, "-I", "-B", "-m", "venv", str(venv)], env=pip_env(), check=True)
    except subprocess.CalledProcessError as error:
        raise InstallError("Could not create the virtual environment. Verify that Python venv and ensurepip work.") from error

    python = str(venv / "bin" / "python")
    pip = [python, "-I", "-B", "-m", "pip", "--require-virtualenv", "--disable-pip-version-check", "--no-cache-dir"]
    try:
        with tempfile.TemporaryDirectory(prefix="disksee-source-") as directory:
            package = wheels[0] if wheels else Path(directory)
            if not wheels:
                copy_project(source, package)
            subprocess.run([*pip, "install", str(package)], cwd=directory, env=pip_env(), check=True)
        subprocess.run([*pip, "check"], env=pip_env(), check=True)
        subprocess.run([str(venv / "bin" / "disksee"), "--version"], env=pip_env(), check=True)
    except subprocess.CalledProcessError as error:
        raise InstallError(
            "DiskSee package installation failed. Check the error above and access to PyPI."
        ) from error


def desktop_entry(template, command):
    path = str(command)
    if any(char in path for char in "=\n\r\t") or any(ord(char) < 32 for char in path):
        raise InstallError("The launcher path cannot contain '=' or control characters.")
    # Exec has argument escaping on top of the desktop entry string escaping.
    quoted = "".join("\\" + char if char in '"`$\\' else char for char in path)
    quoted = quoted.replace("\\", "\\\\").replace("%", "%%")
    try_exec = path.replace("\\", "\\\\")
    keys = "Exec=disksee\nTryExec=disksee\n"
    if keys not in template:
        raise InstallError("The DiskSee desktop launcher template is invalid.")
    return template.replace(keys, f'Exec="{quoted}"\nTryExec={try_exec}\n')


def prepare_release(source, release, command):
    for name in LICENSE_FILES:
        shutil.copyfile(source / name, release / name)
    share = release / "share"
    share.mkdir()
    shutil.copyfile(source / "assets" / "disksee-icon.png", share / "disksee.png")
    shutil.copyfile(source / "assets/disksee.svg.tpl", share / "disksee.svg.tpl")
    template = (source / "disksee.desktop").read_text(encoding="utf-8")
    (share / "disksee.desktop").write_text(desktop_entry(template, command), encoding="utf-8")
    (release / "scripts").mkdir()
    shutil.copyfile(source / "scripts" / "user_install.py", release / "scripts" / "user_install.py")
    shutil.copyfile(source / "uninstall.sh", release / "uninstall.sh").chmod(0o755)
    install_package(source, release)


def icon_overlays(app, installing):
    # Omarchy reads these directories relative to HOME even with custom XDG paths.
    home = Path.home()
    target = app / "current/share/disksee.svg.tpl"
    overlays = {}
    for name in ("arcade", "papercraft"):
        directory = home / ".config/omarchy/icons" / name
        path = directory / target.name
        if linked_to(path, target):
            overlays[path] = target
        elif (installing and shutil.which("omarchy-theme-icon-palette")
              and not directory.is_symlink() and not present(directory / ".git")
              and not present(path) and not present(directory / "disksee.svg")):
            overlays[path] = target
    return overlays


def refresh_icons(overlays):
    if overlays and shutil.which("omarchy-theme-set-icons"):
        try:
            env = os.environ.copy()
            env.setdefault("OMARCHY_PATH", "/usr/share/omarchy")
            subprocess.run(["omarchy-theme-set-icons"], env=env, check=True)
        except (OSError, subprocess.CalledProcessError):
            print("DiskSee icon refresh deferred until the next theme change.", file=sys.stderr)


def install(source, app, links):
    for path, target in links.items():
        if present(path) and not linked_to(path, target):
            raise InstallError(f"Refusing to overwrite {path}. Move it aside only if it belongs to you.")
    new_app = not present(app)
    if not new_app:
        if not owned(app):
            raise InstallError(f"Refusing to use unmanaged data directory {app}.")
    else:
        app.mkdir(mode=0o700, parents=True)
        (app / MARKER).write_bytes(OWNER)
    current = app / "current"
    previous = active_release(app)
    for entry in managed_releases(app):
        check_release_mounts(entry)
    release = Path(tempfile.mkdtemp(prefix="release-", dir=app))
    created = []
    switched = False
    published = False
    try:
        (release / MARKER).write_bytes(OWNER)
        command = next(iter(links))
        prepare_release(source, release, command)
        if previous is None:
            current.symlink_to(release.name)
        elif active_release(app) == previous:
            switch_current(current, release, release)
        else:
            raise InstallError("The active installation changed during setup.")
        switched = True
        overlays = icon_overlays(app, installing=True)
        for path, target in (links | overlays).items():
            if not linked_to(path, target):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.symlink_to(target)
                created.append((path, target))
        published = True
    finally:
        if not published:
            for path, target in created:
                if linked_to(path, target):
                    path.unlink()
            if switched and linked_to(current, Path(release.name)):
                if previous is None:
                    current.unlink()
                else:
                    switch_current(current, previous, release)
            remove_release(release)
            if new_app:
                remove_empty_app(app)

    refresh_icons(overlays)
    clean_releases(app, keep=release)
    print(f"Installed DiskSee for this user. Command: {command}")
    if str(command.parent) not in os.get_exec_path():
        print(f"Add {command.parent} to PATH to run disksee by name, or use the installed desktop launcher.")
    print(f"To uninstall, run {current / 'uninstall.sh'}.")


def uninstall(app, links):
    if not present(app):
        print("DiskSee is not installed at this location.")
        return
    if not owned(app):
        raise InstallError(f"Refusing to remove unmanaged data directory {app}.")
    release = active_release(app)
    for entry in managed_releases(app):
        check_release_mounts(entry)
    overlays = icon_overlays(app, installing=False)
    for path, target in (links | overlays).items():
        if linked_to(path, target):
            path.unlink()
        elif present(path):
            print(f"Left unrelated file in place: {path}")
    if release is not None:
        (app / "current").unlink()
    refresh_icons(overlays)
    clean_releases(app)
    if not remove_empty_app(app):
        print(f"Left unrecognized files in place in {app}.")
    print("DiskSee was uninstalled.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("install", "uninstall"))
    args = parser.parse_args()
    if sys.platform != "linux" or sys.version_info < (3, 11):
        parser.exit(1, "DiskSee installation requires Linux and Python 3.11 or newer.\n")
    try:
        local, app, links = install_paths()
        if args.action == "install":
            local.mkdir(parents=True, exist_ok=True)
        elif not present(app):
            print("DiskSee is not installed at this location.")
            return
        with install_lock(local if local.is_dir() else app.parent):
            if args.action == "install":
                install(Path(__file__).resolve().parents[1], app, links)
            else:
                uninstall(app, links)
    except (InstallError, OSError) as error:
        parser.exit(1, f"DiskSee: {error}\n")


if __name__ == "__main__":
    main()
