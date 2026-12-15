#!/usr/bin/env bash
# Keep the entry point last so a truncated curl stream cannot start installation.
set -euo pipefail

main() {
    if ! command -v python3 >/dev/null; then
        printf 'DiskSee requires Python 3.11 or newer. Install python3 with your distribution package manager.\n' >&2
        return 1
    fi
    # Bash reports its own name as BASH_SOURCE when reading from a pipe.
    local source_file=${BASH_SOURCE[0]:-}
    if [[ ${1:-} != --quick && -f $source_file &&
          ${source_file##*/} != "${BASH##*/}" && ! $source_file -ef $BASH ]]; then
        local directory
        directory=$(CDPATH='' cd -- "$(dirname -- "$source_file")" && pwd)
        if [[ -f $directory/scripts/user_install.py ]]; then
            exec python3 -I -B "$directory/scripts/user_install.py" install "$@"
        fi
    fi
    if [[ ${1:-} == --quick ]]; then
        shift
    fi
    exec python3 -I -B - "$@" <<'PY'
import argparse
import contextlib
import email
import fcntl
import hashlib
import importlib.util
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

REPOSITORY = "StaleUser0101/DiskSee"
RELEASE_BASE = f"https://github.com/{REPOSITORY}/releases/download"
VERSION = r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)"
ARCH_DISTROS = {"arch", "archlinux", "omarchy", "cachyos", "endeavouros", "manjaro", "garuda", "artix"}
MARKER = ".disksee-owner"
OWNER = b"DiskSee per-user installation v1\n"


class InstallError(Exception):
    pass


def run(*command, **options):
    return subprocess.run(command, text=True, **options)


def require(*commands):
    for command in commands:
        if not shutil.which(command):
            raise InstallError(f"Missing command {command}. Install it with your distribution package manager.")


def download(url, output):
    result = run(
        "curl", "--disable", "--proto", "=https", "--proto-redir", "=https",
        "--location", "--fail", "--show-error", "--silent", "--connect-timeout", "15",
        "--max-time", "180", "--retry", "2", "--output", str(output),
        "--write-out", "%{http_code}", url, stdout=subprocess.PIPE,
    )
    if result.returncode:
        if result.stdout in {"403", "429"}:
            raise InstallError("GitHub denied or rate-limited the download. Try again later.")
        raise InstallError(f"Download failed for {url} (HTTP {result.stdout or 'unknown'}). Check your connection and the release assets.")


def release_assets(scratch, native, arch):
    metadata = scratch / "release.json"
    download(f"https://api.github.com/repos/{REPOSITORY}/releases/latest", metadata)
    try:
        release = json.loads(metadata.read_text(encoding="utf-8"))
        tag = release["tag_name"]
        if release["draft"] is not False or release["prerelease"] is not False or not re.fullmatch("v" + VERSION, tag):
            raise ValueError("expected a stable vMAJOR.MINOR.PATCH tag")
        version = tag[1:]
        assets = {}
        for asset in release["assets"]:
            name = asset["name"]
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]*", name) or name in assets:
                raise ValueError("invalid or duplicate asset name")
            assets[name] = asset
        package_version = version
        package_arch = None
        name = f"disksee-{version}-linux.tar.gz"
        manifest = "SHA256SUMS"
        if native:
            prefix = rf"disksee-({re.escape(version)}-[0-9]+(?:\.[0-9]+)?)"
            for package_arch in (arch, "any"):
                pattern = rf"{prefix}-{re.escape(package_arch)}\.pkg\.tar\.zst"
                matches = [(item, match[1]) for item in assets if (match := re.fullmatch(pattern, item))]
                if matches:
                    break
            if len(matches) != 1:
                raise ValueError("expected exactly one Arch package for this architecture. Try --quick --standalone")
            name, package_version = matches[0]
            manifest = "SHA256SUMS-arch"
        for item in (name, manifest):
            asset = assets[item]
            if asset["state"] != "uploaded" or asset["browser_download_url"] != f"{RELEASE_BASE}/{tag}/{item}":
                raise ValueError(f"invalid release asset {item}")
        return version, package_version, package_arch, name, manifest
    except (KeyError, TypeError, ValueError) as error:
        raise InstallError(f"Invalid GitHub release metadata or missing release asset ({error}).") from error


def fetch_verified(scratch, version, name, manifest):
    print(f"Downloading {name} and {manifest}", flush=True)
    for item in (manifest, name):
        download(f"{RELEASE_BASE}/v{version}/{item}", scratch / item)
    pattern = r"([a-fA-F0-9]{64}) [ *]" + re.escape(name)
    entries = [match[1].lower() for line in (scratch / manifest).read_text(encoding="ascii").splitlines()
               if (match := re.fullmatch(pattern, line))]
    if len(entries) != 1:
        raise InstallError(f"Expected one SHA-256 entry for {name} in {manifest}.")
    package = scratch / name
    with package.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest != entries[0]:
        raise InstallError(f"Checksum verification failed for {name}.")
    print(f"{name}: OK", flush=True)
    return package


def query(*command):
    result = run(*command, capture_output=True)
    if result.returncode:
        raise InstallError(f"{command[0]} {command[1]} failed. {result.stderr.strip()}")
    return result.stdout


def verify_native(package, version, arch):
    require("bsdtar")
    fields = {}
    info = query("bsdtar", "-xOf", str(package), ".PKGINFO")
    for line in info.splitlines():
        key, sep, value = line.partition(" = ")
        if sep:
            fields.setdefault(key, []).append(value)
    identity = query("pacman", "-Qp", str(package)).strip()
    if (identity != f"disksee {version}" or fields.get("pkgname") != ["disksee"]
            or fields.get("pkgver") != [version] or fields.get("arch") != [arch]):
        raise InstallError("Unexpected native package name, version, or architecture.")
    paths = query("bsdtar", "-tf", str(package)).splitlines()
    pattern = r"(?:\./)?usr/lib/python([0-9]+\.[0-9]+)/site-packages/disksee/__init__\.py"
    versions = [match[1] for path in paths if (match := re.fullmatch(pattern, path))]
    system_python = run("/usr/bin/python3", "-I", "-c",
                        'import sys; print("%d.%d" % sys.version_info[:2])',
                        capture_output=True, check=True).stdout.strip()
    if versions != [system_python]:
        raise InstallError(f"Native package Python version ({', '.join(versions) or 'unknown'}) "
                           f"is incompatible with system Python {system_python}. Use --quick --standalone.")
    dependencies = fields.get("depend", [])
    if not dependencies or any(not re.fullmatch(r"[\w@.+-]+(?:[<>=]{1,2}[\w:.+~-]+)?", dep) for dep in dependencies):
        raise InstallError("Missing or invalid native dependency metadata.")
    plan = run("pacman", "-Up", "--noconfirm", "--print-format", "%n %v", "--", str(package),
               stdin=subprocess.DEVNULL, capture_output=True)
    if plan.returncode or f"disksee {version}" not in plan.stdout.splitlines():
        detail = plan.stderr.strip() or "Pacman could not resolve a transaction for the selected package."
        raise InstallError(f"Install compatible dependencies through Pacman or use --quick --standalone.\n{detail}")
    for line in plan.stdout.splitlines():
        if line.startswith("python "):
            next_python = re.match(r"python (?:[0-9]+:)?([0-9]+\.[0-9]+)", line)
            if not next_python or next_python[1] != system_python:
                raise InstallError("The Pacman transaction would change the Python minor version. "
                                   "Use a matching native build or --quick --standalone.")


def prepare_standalone(package, version):
    for module in ("venv", "ensurepip"):
        if importlib.util.find_spec(module) is None:
            raise InstallError("Standalone installation needs venv and ensurepip. On Debian or Ubuntu install python3-venv.")
    root = f"disksee-{version}-linux"
    wheel = f"disksee-{version}-py3-none-any.whl"
    required = {"install.sh", "uninstall.sh", "scripts/user_install.py", "disksee.desktop",
                "assets/disksee-icon.png", "LICENSE", "THIRD_PARTY_NOTICES.md", wheel}
    destination = package.parent
    with tarfile.open(package, "r:gz") as archive:
        paths = {}
        for member in archive.getmembers():
            path = PurePosixPath(member.name)
            if (not path.parts or path.parts[0] != root or ".." in path.parts or path in paths
                    or not (member.isfile() or member.isdir()) or (len(path.parts) == 1 and not member.isdir())):
                raise InstallError("Unexpected path or file type in standalone archive.")
            paths[path] = member
        if any(not (member := paths.get(PurePosixPath(root, name))) or not member.isfile() for name in required):
            raise InstallError("Standalone archive is missing its installer, wheel, or support files.")
        wheels = [path.name for path in paths if len(path.parts) == 2 and path.match("disksee-*.whl")]
        if wheels != [wheel]:
            raise InstallError("Expected exactly one DiskSee wheel in the standalone archive.")
        # This also supports Python 3.11 installations without tarfile extraction filters.
        for path, member in paths.items():
            target = destination.joinpath(*path.parts)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.extractfile(member) as source, target.open("xb") as output:
                    shutil.copyfileobj(source, output)

    source = destination / root
    dist = f"disksee-{version}.dist-info"
    with zipfile.ZipFile(source / wheel) as packed:
        for name in ("METADATA", "WHEEL"):
            if packed.namelist().count(f"{dist}/{name}") != 1:
                raise InstallError("Missing or duplicate standalone wheel metadata.")
        metadata = email.message_from_bytes(packed.read(f"{dist}/METADATA"))
        wheel_info = email.message_from_bytes(packed.read(f"{dist}/WHEEL"))
    if (metadata.get_all("Name") != ["disksee"] or metadata.get_all("Version") != [version]
            or wheel_info.get_all("Tag") != ["py3-none-any"]
            or wheel_info.get_all("Root-Is-Purelib") != ["true"]
            or not metadata.get("Requires-Python") or not metadata.get_all("Requires-Dist")):
        raise InstallError("Unexpected standalone wheel identity, Python requirement, or dependency metadata.")
    print("Checking standalone Python and wheel compatibility", flush=True)
    probe = destination / "wheel-check"
    env = {key: value for key, value in os.environ.items() if not key.startswith("PIP_")}
    env["PIP_CONFIG_FILE"] = os.devnull
    if run(sys.executable, "-I", "-B", "-m", "venv", str(probe), env=env).returncode:
        raise InstallError("Could not create a temporary environment. Check Python venv and ensurepip support.")
    result = run(str(probe / "bin/python"), "-I", "-B", "-m", "pip", "--disable-pip-version-check",
                 "install", "--dry-run", "--no-index", "--no-deps", "--ignore-installed",
                 str(source / wheel), env=env)
    if result.returncode:
        raise InstallError("The standalone wheel is incompatible with this Python. See pip's error above.")
    # The embedded installer resolves runtime dependencies and checks them
    # before publishing the staged environment.
    return source / "install.sh"


def present(path):
    return path.exists() or path.is_symlink()


def owned(path):
    marker = path / MARKER
    return (path.is_dir() and not path.is_symlink() and marker.is_file()
            and not marker.is_symlink() and marker.read_bytes() == OWNER)


def install_paths():
    home = Path.home()
    data = Path(os.environ.get("XDG_DATA_HOME", ""))
    if not home.is_absolute():
        raise InstallError("HOME must be an absolute path.")
    if not data.is_absolute():
        data = home / ".local/share"
    local = home / ".local"
    app = data / "disksee"
    current = app / "current"
    links = {
        local / "bin/disksee": current / "venv/bin/disksee",
        data / "applications/disksee.desktop": current / "share/disksee.desktop",
        data / "icons/hicolor/512x512/apps/disksee.png": current / "share/disksee.png",
    }
    return local, app, links


def standalone_install(app, links):
    for path, target in links.items():
        if present(path) and (not path.is_symlink() or path.readlink() != target):
            raise InstallError(f"Unrecognized file at {path}. Inspect it before retrying.")
    if present(app) and not owned(app):
        raise InstallError(f"Unrecognized data directory {app}. Inspect XDG_DATA_HOME before retrying.")
    current = app / "current"
    if not present(current) and not any(map(present, links)):
        return None, None
    if current.is_symlink():
        target = str(current.readlink())
        if re.fullmatch(r"release-[a-z0-9_]{8}", target) and owned(app / target):
            release = app / target
            metadata = list(release.glob("venv/lib/python*/site-packages/disksee-*.dist-info"))
            if len(metadata) == 1 and (match := re.fullmatch(rf"disksee-({VERSION})\.dist-info", metadata[0].name)):
                return match[1], release
    raise InstallError(f"Cannot identify a managed standalone version at {current}. Use the original XDG_DATA_HOME and inspect that installation.")


def native_install(pacman):
    if pacman:
        result = run("pacman", "-Q", "disksee", capture_output=True)
        if result.returncode == 0 and (match := re.fullmatch(r"disksee (\S+)", result.stdout.strip())):
            return match[1]
        if result.returncode != 1 or result.stdout.strip():
            raise InstallError("Cannot identify the installed Pacman version of DiskSee.")
    return None


def compare_versions(installed, available, pacman=False):
    if installed is None:
        return -1
    if pacman:
        require("vercmp")
        result = run("vercmp", installed, available, capture_output=True, check=True)
        return int(result.stdout)
    current, latest = (tuple(map(int, version.split("."))) for version in (installed, available))
    return (current > latest) - (current < latest)


@contextlib.contextmanager
def migration_lock(local, app, links, expected):
    fd = os.open(local if local.is_dir() else app.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise InstallError("Another DiskSee installation or removal is in progress. Try again after it finishes.") from error
        if standalone_install(app, links) != expected:
            raise InstallError("The standalone installation changed. Run the installer again.")
        yield
    finally:
        os.close(fd)


def retire_standalone(app, links, release):
    current = app / "current"
    removed = []
    overlays = {Path.home() / ".config/omarchy/icons" / name / "disksee.svg.tpl":
                current / "share/disksee.svg.tpl" for name in ("arcade", "papercraft")}
    try:
        for path, target in (*overlays.items(), *links.items(), (current, Path(release.name))):
            if path.is_symlink() and path.readlink() == target:
                removed.append((path, target))
                path.unlink()
    except BaseException:
        for path, target in reversed(removed):
            if not present(path):
                path.symlink_to(target)
        raise
    # Retain the previous, now-inactive release as a recovery copy. The existing
    # user installer can remove it safely with its ownership and mount checks.
    print(f"Previous standalone release retained for recovery at {release}.")
    print(f"To remove its managed files, run {shlex.quote(str(release / 'uninstall.sh'))} with the original XDG_DATA_HOME.")


def distro_info():
    info = {}
    release = Path("/etc/os-release")
    if not release.is_file():
        release = Path("/usr/lib/os-release")
    for line in run("cat", str(release), capture_output=True, check=True).stdout.splitlines():
        key, _, value = line.partition("=")
        info[key] = value.strip("\"'")
    distro = info.get("ID", "")
    if not re.fullmatch(r"[a-z0-9._-]+", distro):
        raise InstallError("Missing or invalid ID in os-release.")
    return info.get("PRETTY_NAME") or distro, bool(ARCH_DISTROS.intersection([distro, *info.get("ID_LIKE", "").split()]))


def install(args, scratch):
    distro, arch_based = distro_info()
    print(f"DiskSee on {distro}", flush=True)
    native = arch_based and not args.standalone
    if native:
        require("pacman")
    pacman = shutil.which("pacman")
    local, app, links = install_paths()
    standalone = standalone_install(app, links)
    standalone_version, previous = standalone
    native_version = native_install(pacman)
    command = Path(shutil.which("disksee")) if shutil.which("disksee") else None
    wrapper = next(iter(links))
    if command and not ((previous and command == wrapper)
                        or (native_version and command.resolve() == Path("/usr/bin/disksee"))):
        raise InstallError(f"An independently managed DiskSee command is on PATH at {command}. Resolve it and retry.")
    for method, installed in (("native", native_version), ("standalone", standalone_version)):
        if installed:
            print(f"Installed ({method}) {installed}", flush=True)
    version, package_version, arch, asset, manifest = release_assets(scratch, native, os.uname().machine)
    print(f"Latest stable release v{version}", flush=True)
    native_comparison = compare_versions(native_version, package_version, pacman=True)
    standalone_comparison = compare_versions(standalone_version, version)
    if max(native_comparison, standalone_comparison) > 0:
        print("A newer DiskSee version is already installed. Skipping installation.")
        return
    if (native and native_comparison == 0 and not previous) or (not native and standalone_comparison == 0):
        print("The latest version is already installed.")
        return
    method = "native Arch package (Pacman)" if native else "standalone (per user)"
    print(f"Installation method: {method}", flush=True)
    if native and native_comparison != 0:
        require("sudo")
    try:
        terminal = open("/dev/tty", "r", buffering=1)
    except OSError as error:
        raise InstallError("An interactive terminal is required to confirm installation.") from error
    with terminal, open("/dev/tty", "w", buffering=1) as prompt:
        installer = None
        package = None
        if not native or native_comparison != 0:
            package = fetch_verified(scratch, version, asset, manifest)
            if native:
                verify_native(package, package_version, arch)
            else:
                installer = prepare_standalone(package, version)
        action = f"Install DiskSee v{version} via {method}"
        if native and previous:
            action += " and deactivate the per-user installation after verifying the native copy"
        elif not native and native_version:
            action += " and use the per-user copy while retaining the native package as a fallback"
        prompt.write(f"Close any running DiskSee session. {action}? [y/N] ")
        prompt.flush()
        if terminal.readline().strip().lower() not in {"y", "yes"}:
            print("Installation cancelled.")
            return
        if native_install(pacman) != native_version or standalone_install(app, links) != standalone:
            raise InstallError("An installed version changed. Run the installer again.")
        if not native:
            if run("bash", str(installer), stdin=terminal).returncode:
                raise InstallError("The embedded installer failed. Check the error above, Python's venv support, and PyPI access.")
            if standalone_install(app, links)[0] != version:
                raise InstallError("The standalone installer did not activate the selected version.")
            print(f"DiskSee v{version} is ready at {wrapper}")
            return
        lock = migration_lock(local, app, links, standalone) if previous else contextlib.nullcontext()
        with lock:
            if package is not None:
                if run("sudo", "pacman", "-U", "--needed", "--", str(package), stdin=terminal).returncode:
                    raise InstallError("Pacman installation failed. Check the transaction output and retry.")
            if native_install(pacman) != package_version:
                raise InstallError("Pacman did not install the selected version. The standalone copy is still available if present.")
            result = run("/usr/bin/disksee", "--version", capture_output=True)
            if result.returncode or result.stdout.strip() != f"disksee {version}":
                raise InstallError("The native command failed its version check. Check /usr/bin/disksee --version and Pacman dependencies.")
            if previous:
                retire_standalone(app, links, previous)
        print(f"DiskSee v{version} is ready at /usr/bin/disksee")


def main():
    parser = argparse.ArgumentParser(prog="disksee-install", description="Install the latest stable DiskSee release.")
    parser.add_argument("--standalone", action="store_true", help="use the per-user installer on any Linux distribution")
    args = parser.parse_args()
    if os.geteuid() == 0:
        raise InstallError("Run this installer as your regular user.")
    if sys.platform != "linux" or sys.version_info < (3, 11):
        raise InstallError("The installer requires Linux and Python 3.11 or newer.")
    require("curl", "bash", "cat")
    with tempfile.TemporaryDirectory(prefix="disksee-install-") as scratch:
        install(args, Path(scratch))


def interrupted(signum, _frame):
    raise SystemExit(128 + signum)


for sig in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
    signal.signal(sig, interrupted)
try:
    main()
except (InstallError, OSError, ValueError, tarfile.TarError, zipfile.BadZipFile, subprocess.CalledProcessError) as error:
    sys.exit(f"DiskSee: {error}")
PY
}

{ main "$@"; }
