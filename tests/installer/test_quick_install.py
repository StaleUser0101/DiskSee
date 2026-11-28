"""Quick installer tests using a pseudo-terminal, fake release assets, and fake Pacman."""

import errno
import hashlib
import io
import json
import os
from pathlib import Path
import pty
import select
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from unittest.mock import patch
import zipfile

INSTALLER = Path(__file__).resolve().parents[2] / "install.sh"
BASE = "https://github.com/StaleUser0101/DiskSee/releases/download"
TAG = "v0.1.0"
PACKAGE = "disksee-0.1.0-1-any.pkg.tar.zst"
ROOT = "disksee-0.1.0-linux"
ARCHIVE = ROOT + ".tar.gz"
WHEEL = "disksee-0.1.0-py3-none-any.whl"
OWNER = "DiskSee per-user installation v1\n"

MOCK = r'''
import os
from pathlib import Path
import re
import shutil
import sys

name = Path(sys.argv[0]).name
args = sys.argv[1:]
fixture = Path(os.environ["FIXTURE"])
with (fixture / "calls").open("a") as log:
    print(name, *args, file=log)

if name == "cat":
    assert args == ["/etc/os-release"], args
    print((fixture / "os-release").read_text(), end="")
elif name == "curl":
    assert args[0] == "--disable"
    assert args[args.index("--proto") + 1] == "=https"
    assert args[args.index("--proto-redir") + 1] == "=https"
    url = args[-1]
    assert url.startswith(("https://api.github.com/repos/StaleUser0101/DiskSee/",
                           "https://github.com/StaleUser0101/DiskSee/releases/download/v0.1.0/"))
    output = Path(args[args.index("--output") + 1])
    asset = url.rsplit("/", 1)[-1]
    if asset == os.environ.get("FAIL_ASSET"):
        output.write_text("partial")
        print("429", end="")
        sys.exit(22)
    shutil.copyfile(fixture / asset, output)
    print("200", end="")
elif name == "pacman":
    if args == ["-Q", "disksee"]:
        database = fixture / "native"
        if not database.exists():
            sys.exit(1)
        print("disksee", database.read_text())
    elif args[0] == "-Qp":
        print("disksee", "0.1.0-1")
    else:
        assert args[:-1] == ["-Up", "--noconfirm", "--print-format", "%n %v", "--"], args
        if os.environ.get("MISSING_DEP"):
            print("python-textual>=8.2.8")
            sys.exit(127)
        print("disksee 0.1.0-1")
        if os.environ.get("PLANNED_PYTHON"):
            print("python", os.environ["PLANNED_PYTHON"])
elif name == "bsdtar":
    if args[0] == "-xOf":
        print("pkgname = " + os.environ.get("PACKAGE_NAME", "disksee"))
        print("pkgver = " + os.environ.get("PACKAGE_VERSION", "0.1.0-1"))
        print("arch = " + os.environ.get("PACKAGE_ARCH", "any"))
        print("depend = python>=3.11\ndepend = python-textual>=8.2.8")
    else:
        assert args[0] == "-tf"
        print("usr/lib/python" + os.environ["PACKAGE_PYTHON"] +
              "/site-packages/disksee/__init__.py")
elif name == "vercmp":
    def version(value):
        return tuple(map(int, re.split(r"[.-]", value)))
    installed, available = map(version, args)
    if len(available) == 3:
        installed = installed[:3]
    print((installed > available) - (installed < available))
elif name == "sudo":
    assert args[:4] == ["pacman", "-U", "--needed", "--"], args
    assert sys.stdin.isatty()
    if os.environ.get("FAIL_PACMAN"):
        sys.exit(1)
    (fixture / "native").write_text("0.1.0-1")
elif name == "native-command":
    assert args == ["--version"], args
    if os.environ.get("FAIL_NATIVE_COMMAND"):
        sys.exit(1)
    print("disksee 0.1.0")
else:
    raise AssertionError(name)
'''

EMBEDDED_INSTALL = r"""#!/bin/bash
set -eu
[[ -t 0 ]]
printf 'install\n' >> "$FIXTURE/embedded-calls"
if [[ ${FAIL_EMBEDDED:-} ]]; then
    exit 1
fi
"$TEST_PYTHON" - "$HOME" "$XDG_DATA_HOME" <<'PYTHON'
from pathlib import Path
import sys
home, data = map(Path, sys.argv[1:])
app = data / "disksee"
release = app / "release-00000000"
(release / "venv/lib/python3.14/site-packages/disksee-0.1.0.dist-info").mkdir(parents=True)
for directory in (app, release):
    (directory / ".disksee-owner").write_text("DiskSee per-user installation v1\n")
current = app / "current"
current.unlink(missing_ok=True)
current.symlink_to(release.name)
command = home / ".local/bin/disksee"
command.parent.mkdir(parents=True, exist_ok=True)
if not command.is_symlink():
    command.symlink_to(current / "venv/bin/disksee")
PYTHON
"""


@unittest.skipIf(os.geteuid() == 0, "installer requires an unprivileged user")
class QuickInstallTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="disksee-installer-test-")
        self.addCleanup(temp.cleanup)
        self.fixture = Path(temp.name)
        self.home = self.fixture / "home"
        self.scratch = self.fixture / "tmp"
        self.commands = self.fixture / "commands"
        self.data = self.home / "test data"
        self.app = self.data / "disksee"
        self.wrapper = self.home / ".local/bin/disksee"
        self.launcher = self.data / "applications/disksee.desktop"
        self.icon = self.data / "icons/hicolor/512x512/apps/disksee.png"
        self.system_python = subprocess.check_output(
            ["/usr/bin/python3", "-I", "-c", 'import sys; print("%d.%d" % sys.version_info[:2])'],
            text=True,
        ).strip()
        for directory in (self.home, self.commands, self.scratch):
            directory.mkdir()
        self.env = dict(
            HOME=str(self.home), XDG_DATA_HOME=str(self.data), TMPDIR=str(self.scratch),
            PATH=str(self.commands), TEST_PYTHON=sys.executable, FIXTURE=str(self.fixture),
            PACKAGE_PYTHON=self.system_python, LC_ALL="C",
        )
        (self.commands / "bash").symlink_to("/usr/bin/bash")
        (self.commands / "dirname").symlink_to("/usr/bin/dirname")
        (self.commands / "python3").symlink_to(sys.executable)
        for name in ("cat", "curl", "pacman", "vercmp", "bsdtar", "sudo", "native-command"):
            command = self.commands / name
            command.write_text(f"#!{sys.executable}\n" + MOCK)
            command.chmod(0o755)
        # Redirect only the installed command smoke test, which uses an absolute
        # path deliberately so a standalone copy cannot mask the native command.
        self.source = INSTALLER.read_text().replace(
            'run("/usr/bin/disksee", "--version"', f'run("{self.commands / "native-command"}", "--version"'
        )
        self.script = self.fixture / "install.sh"
        self.script.write_text(self.source)
        self.set_distro("cachyos", "arch")
        (self.fixture / PACKAGE).write_bytes(b"native fixture")
        self.make_archive()
        self.manifest(PACKAGE, "SHA256SUMS-arch")
        self.release = {
            "tag_name": TAG, "draft": False, "prerelease": False,
            "assets": [{"name": name, "state": "uploaded", "browser_download_url": f"{BASE}/{TAG}/{name}"}
                       for name in (PACKAGE, ARCHIVE, "SHA256SUMS-arch", "SHA256SUMS")],
        }

    def set_distro(self, distro, like=""):
        (self.fixture / "os-release").write_text(f'ID={distro}\nID_LIKE="{like}"\n')

    def manifest(self, asset, manifest):
        digest = hashlib.sha256((self.fixture / asset).read_bytes()).hexdigest()
        (self.fixture / manifest).write_text(f"{digest}  {asset}\n")

    def make_archive(self, *, wheel_name="disksee", wheel_tag="py3-none-any", python=">=3.11", extra=None):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as wheel:
            dist = "disksee-0.1.0.dist-info"
            wheel.writestr(f"{dist}/METADATA", f"Name: {wheel_name}\nVersion: 0.1.0\n"
                           f"Requires-Python: {python}\nRequires-Dist: textual>=8.2.8,<9\n")
            wheel.writestr(f"{dist}/WHEEL", f"Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: {wheel_tag}\n")
        files = {
            "install.sh": EMBEDDED_INSTALL.encode(), "uninstall.sh": b"",
            "scripts/user_install.py": b"", "disksee.desktop": b"", "assets/disksee-icon.png": b"",
            "LICENSE": b"", "THIRD_PARTY_NOTICES.md": b"", WHEEL: buffer.getvalue(),
        }
        with tarfile.open(self.fixture / ARCHIVE, "w:gz") as archive:
            for name, data in files.items():
                member = tarfile.TarInfo(f"{ROOT}/{name}")
                member.size = len(data)
                archive.addfile(member, io.BytesIO(data))
            if extra:
                archive.addfile(extra)
        self.manifest(ARCHIVE, "SHA256SUMS")

    def seed_standalone(self, version="0.0.9"):
        release = self.app / "release-12345678"
        (release / f"venv/lib/python3.14/site-packages/disksee-{version}.dist-info").mkdir(parents=True)
        current = self.app / "current"
        current.symlink_to(release.name)
        for path in (self.app, release):
            (path / ".disksee-owner").write_text(OWNER)
        for link, target in ((self.wrapper, "venv/bin/disksee"),
                             (self.launcher, "share/disksee.desktop"), (self.icon, "share/disksee.png")):
            link.parent.mkdir(parents=True)
            link.symlink_to(current / target)
        return release

    def run_install(self, *, answer="y", code=0, interactive=True, streamed=False, args=()):
        (self.fixture / "latest").write_text(json.dumps(self.release))
        command = ["/usr/bin/bash", str(self.script), *args]
        if streamed:
            command = ["/usr/bin/bash", "-o", "pipefail", "-c",
                       '/usr/bin/cat "$1" | bash -s -- "${@:2}"', "bash", str(self.script), *args]
        if not interactive:
            child = subprocess.run(command, cwd=self.fixture, env=self.env, start_new_session=True, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=15)
            status, output = child.returncode, child.stdout
        else:
            pid, master = pty.fork()
            if pid == 0:
                os.chdir(self.fixture)
                os.execve(command[0], command, self.env)
            deadline = time.monotonic() + 15
            output = b""
            sent = False
            try:
                while True:
                    ready, _, _ = select.select([master], [], [], max(0, deadline - time.monotonic()))
                    if not ready:
                        self.fail(f"Installer timed out. Output {output!r}")
                    try:
                        chunk = os.read(master, 65536)
                    except OSError as error:
                        if error.errno != errno.EIO:
                            raise
                        break
                    if not chunk:
                        break
                    output += chunk
                    if not sent and b"[y/N]" in output:
                        os.write(master, (answer + "\n").encode())
                        sent = True
            except BaseException:
                os.killpg(pid, signal.SIGKILL)
                raise
            finally:
                os.close(master)
                status = os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
        output = output.decode()
        self.assertEqual(status, code, output)
        self.assertEqual(list(self.scratch.iterdir()), [], output)
        return output

    def assert_no_install(self):
        self.assertFalse((self.fixture / "embedded-calls").exists())
        calls = self.fixture / "calls"
        self.assertNotIn("sudo ", calls.read_text() if calls.exists() else "")

    def test_arch_family_installs_native(self):
        for distro, like in (("omarchy", ""), ("cachyos", ""), ("other", "arch")):
            with self.subTest(distro=distro):
                self.set_distro(distro, like)
                self.assertIn(f"{PACKAGE}: OK", self.run_install())
                self.assertEqual((self.fixture / "native").read_text(), "0.1.0-1")
                (self.fixture / "native").unlink()

    def test_standalone_through_pipeline(self):
        self.set_distro("debian")
        scripts = self.fixture / "scripts"
        scripts.mkdir()
        scripts.joinpath("user_install.py").write_text("raise SystemExit('wrong local installer')\n")
        self.fixture.joinpath("bash").touch()
        self.assertIn("standalone (per user)", self.run_install(streamed=True))
        self.assertTrue(self.wrapper.is_symlink())
        self.assertNotIn("sudo ", (self.fixture / "calls").read_text())

    def test_local_entry_passes_arguments_to_embedded_installer(self):
        scripts = self.fixture / "scripts"
        scripts.mkdir()
        scripts.joinpath("user_install.py").write_text("import sys; print(*sys.argv[1:])\n")
        self.assertIn("install --help", self.run_install(interactive=False, args=("--help",)))
        self.assert_no_install()

    def test_truncated_stream_performs_no_work(self):
        prefix, entry = self.source.rsplit("\n", 2)[:2]
        with self.subTest("truncated before the entry point"):
            self.script.write_text(prefix + "\n")
            self.run_install(interactive=False, streamed=True)
            self.assertFalse((self.fixture / "calls").exists())
        with self.subTest("truncated inside the entry point"):
            self.assertEqual(entry, '{ main "$@"; }')
            self.script.write_text(prefix + '\n{ main "$@";')
            self.run_install(interactive=False, streamed=True, code=2)
            self.assertFalse((self.fixture / "calls").exists())

    def test_current_or_newer_native_skips_without_terminal(self):
        for installed, message in (("0.1.0-1", "latest version"), ("0.1.0-2", "newer"), ("0.2.0-1", "newer")):
            with self.subTest(installed=installed):
                (self.fixture / "native").write_text(installed)
                self.assertIn(message, self.run_install(interactive=False))
        self.assert_no_install()

    def test_native_revision_upgrade(self):
        (self.fixture / "native").write_text("0.1.0-0")
        self.run_install()
        self.assertEqual((self.fixture / "native").read_text(), "0.1.0-1")

    def test_standalone_current_and_newer(self):
        self.set_distro("fedora")
        release = self.seed_standalone("0.1.0")
        self.assertIn("latest version", self.run_install(interactive=False))
        metadata, = release.glob("venv/lib/python*/site-packages/*.dist-info")
        metadata.rename(metadata.with_name("disksee-0.2.0.dist-info"))
        self.assertIn("newer", self.run_install(interactive=False))
        self.set_distro("arch")
        self.assertIn("newer", self.run_install(interactive=False))
        self.assert_no_install()

    def test_decline_and_no_terminal(self):
        self.assertIn("cancelled", self.run_install(answer=""))
        self.assertIn("interactive terminal", self.run_install(interactive=False, code=1))
        self.assert_no_install()

    def test_bad_release_metadata(self):
        for bad in ({"prerelease": True}, {"draft": True}, {"tag_name": "v0.1.0-rc1"}, {"assets": []}):
            with self.subTest(bad=bad):
                original = self.release.copy()
                self.release.update(bad)
                self.assertIn("Invalid GitHub release", self.run_install(code=1))
                self.release = original
        self.release["assets"][0]["browser_download_url"] = "https://example.org/package"
        self.assertIn("invalid release asset", self.run_install(code=1))
        self.assert_no_install()

    def test_download_failure_and_corruption(self):
        self.env["FAIL_ASSET"] = PACKAGE
        self.assertIn("rate-limited", self.run_install(code=1))
        del self.env["FAIL_ASSET"]
        (self.fixture / PACKAGE).write_bytes(b"wrong contents")
        self.assertIn("Checksum verification failed", self.run_install(code=1))
        manifest = self.fixture / "SHA256SUMS-arch"
        manifest.write_text(manifest.read_text() * 2)
        self.assertIn("Expected one SHA-256 entry", self.run_install(code=1))
        self.assert_no_install()

    def test_native_validation(self):
        for field, value, message in (
            ("PACKAGE_NAME", "other", "Unexpected native package"),
            ("PACKAGE_VERSION", "0.1.1-1", "Unexpected native package"),
            ("PACKAGE_ARCH", "aarch64", "Unexpected native package"),
            ("PACKAGE_PYTHON", "3.99", "incompatible with system Python"),
            ("MISSING_DEP", "1", "Install compatible dependencies"),
            ("PLANNED_PYTHON", "3.99.0-1", "change the Python minor version"),
        ):
            with self.subTest(field=field):
                with patch.dict(self.env, {field: value}):
                    self.assertIn(message, self.run_install(code=1))
        self.assert_no_install()

    def test_standalone_rejects_invalid_archive_and_wheel(self):
        self.set_distro("fedora")
        link = tarfile.TarInfo(f"{ROOT}/escape")
        link.type = tarfile.SYMTYPE
        link.linkname = "/etc/passwd"
        for extra in (link, tarfile.TarInfo(f"{ROOT}/../escape")):
            self.make_archive(extra=extra)
            self.assertIn("Unexpected path", self.run_install(code=1))
        for options in ({"wheel_name": "other"}, {"wheel_tag": "cp314-cp314-linux_x86_64"}):
            self.make_archive(**options)
            self.assertIn("Unexpected standalone wheel", self.run_install(code=1))
        self.assert_no_install()

    def test_standalone_python_incompatibility(self):
        self.set_distro("fedora")
        self.make_archive(python=">=99")
        self.assertIn("incompatible with this Python", self.run_install(code=1))
        self.assert_no_install()

    def test_migration_rolls_back_partial_deactivation(self):
        self.seed_standalone()
        (self.fixture / "native").write_text("0.1.0-1")
        self.launcher.parent.chmod(0o500)
        try:
            self.assertIn("Permission denied", self.run_install(code=1))
        finally:
            self.launcher.parent.chmod(0o700)
        self.assertTrue(self.wrapper.is_symlink())
        self.assertTrue(self.launcher.is_symlink())
        self.assertTrue((self.app / "current").is_symlink())
        self.assert_no_install()

    def test_migrate_keeps_recovery_files_and_settings(self):
        release = self.seed_standalone()
        unrelated = self.app / "notes"
        unrelated.write_text("keep")
        settings = self.home / ".config/disksee/preferences"
        settings.parent.mkdir(parents=True)
        settings.write_text("keep settings")
        self.assertIn("retained for recovery", self.run_install())
        for path in (self.wrapper, self.launcher, self.icon, self.app / "current"):
            self.assertFalse(path.is_symlink())
        self.assertTrue(release.is_dir())
        self.assertEqual(unrelated.read_text(), "keep")
        self.assertEqual(settings.read_text(), "keep settings")

    def test_migration_from_standalone_to_current_native_uses_no_sudo(self):
        self.seed_standalone()
        (self.fixture / "native").write_text("0.1.0-1")
        self.assertIn("retained for recovery", self.run_install())
        self.assertFalse(self.wrapper.is_symlink())
        self.assert_no_install()

    def test_failed_native_migration_leaves_standalone_active(self):
        self.seed_standalone()
        for failure, message in (("FAIL_PACMAN", "Pacman installation failed"),
                                 ("FAIL_NATIVE_COMMAND", "failed its version check")):
            self.env[failure] = "1"
            self.assertIn(message, self.run_install(code=1))
            del self.env[failure]
            for path in (self.wrapper, self.launcher, self.icon, self.app / "current"):
                self.assertTrue(path.is_symlink())

    def test_migrate_to_standalone_preserves_native(self):
        (self.fixture / "native").write_text("0.1.0-1")
        self.env["FAIL_EMBEDDED"] = "1"
        self.assertIn("embedded installer failed", self.run_install(code=1, args=("--standalone",)))
        self.assertFalse(self.wrapper.is_symlink())
        del self.env["FAIL_EMBEDDED"]
        self.assertIn("retaining the native package", self.run_install(args=("--standalone",)))
        self.assertTrue(self.wrapper.is_symlink())
        self.assertEqual((self.fixture / "native").read_text(), "0.1.0-1")
        self.assertNotIn("sudo ", (self.fixture / "calls").read_text())

    def test_unmanaged_paths_left_intact(self):
        self.wrapper.parent.mkdir(parents=True)
        self.wrapper.write_text("mine")
        self.assertIn("Unrecognized file", self.run_install(code=1))
        self.assertEqual(self.wrapper.read_text(), "mine")
        self.assert_no_install()


if __name__ == "__main__":
    unittest.main()
