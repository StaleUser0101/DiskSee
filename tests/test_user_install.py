import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from scripts import user_install


class UserInstallTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name) / "home"
        self.data = Path(temporary.name) / "xdg-data"
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.home), "XDG_DATA_HOME": str(self.data)}))
        self.enterContext(patch.object(user_install.shutil, "which", return_value=None))
        _, self.app, self.links = user_install.install_paths()

    def test_foreign_public_entry_and_data_directory_are_never_replaced(self):
        command = next(iter(self.links))
        command.parent.mkdir(parents=True)
        command.symlink_to(self.home / "missing")
        with self.assertRaisesRegex(user_install.InstallError, "overwrite"):
            user_install.install(self.home, self.app, self.links)
        self.assertEqual(command.readlink(), self.home / "missing")
        self.assertFalse(self.app.exists())

        command.unlink()
        self.app.mkdir(parents=True)
        unrelated = self.app / "data.txt"
        unrelated.write_text("keep me")
        with self.assertRaisesRegex(user_install.InstallError, "unmanaged"):
            user_install.install(self.home, self.app, self.links)
        with self.assertRaisesRegex(user_install.InstallError, "unmanaged"):
            user_install.uninstall(self.app, self.links)
        self.assertEqual(unrelated.read_text(), "keep me")

    def test_failed_upgrade_keeps_old_release_and_removal_preserves_other_files(self):
        with patch.object(user_install, "prepare_release"), redirect_stdout(io.StringIO()):
            user_install.install(self.home, self.app, self.links)
        first = user_install.active_release(self.app)

        with patch.object(user_install, "prepare_release", side_effect=user_install.InstallError("build failed")):
            with self.assertRaisesRegex(user_install.InstallError, "build failed"):
                user_install.install(self.home, self.app, self.links)
        self.assertEqual(user_install.active_release(self.app), first)
        self.assertEqual(list(self.app.glob("release-*")), [first])
        self.assertTrue(all(user_install.linked_to(link, target) for link, target in self.links.items()))

        command = next(iter(self.links))
        command.unlink()
        command.write_text("foreign command")
        unrelated = self.app / "user-file.txt"
        unrelated.write_text("keep me")
        with redirect_stdout(io.StringIO()):
            user_install.uninstall(self.app, self.links)
        self.assertEqual(command.read_text(), "foreign command")
        self.assertEqual(unrelated.read_text(), "keep me")
        self.assertFalse(first.exists())
        self.assertFalse(any(link.is_symlink() for link in self.links))

    def test_failed_first_install_cleans_its_staging_area(self):
        with patch.object(user_install, "prepare_release", side_effect=user_install.InstallError("build failed")):
            with self.assertRaisesRegex(user_install.InstallError, "build failed"):
                user_install.install(self.home, self.app, self.links)
        self.assertFalse(self.app.exists())
        self.assertFalse(any(link.is_symlink() for link in self.links))

    def test_new_launcher_target_exists_when_the_link_is_created(self):
        def prepare(_source, release, _command):
            for target in self.links.values():
                relative = target.relative_to(self.app / "current")
                file = release / relative
                file.parent.mkdir(parents=True, exist_ok=True)
                file.touch()

        original_symlink = Path.symlink_to
        seen = set()

        def symlink(path, target):
            if path in self.links:
                self.assertTrue(target.is_file())
                seen.add(path)
            original_symlink(path, target)

        with (
            patch.object(user_install, "prepare_release", side_effect=prepare),
            patch.object(Path, "symlink_to", symlink),
            redirect_stdout(io.StringIO()),
        ):
            user_install.install(self.home, self.app, self.links)
        self.assertEqual(seen, set(self.links))

    def test_remove_release_refuses_to_cross_a_nested_mount(self):
        release = self.data / "release-fixture"
        release.mkdir(parents=True)
        data = f"1 0 0:42 / {release}/mounted\\040data rw - tmpfs tmpfs rw\n"
        with patch.object(Path, "read_bytes", return_value=data.encode()):
            with self.assertRaisesRegex(user_install.InstallError, "mounted data"):
                user_install.remove_release(release)
        self.assertTrue(release.is_dir())

    def test_relative_xdg_directory_uses_default(self):
        with patch.dict(os.environ, {"HOME": str(self.home), "XDG_DATA_HOME": "relative"}):
            _, app, _ = user_install.install_paths()
        self.assertEqual(app, self.home / ".local" / "share" / "disksee")
