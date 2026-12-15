import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

from scripts import user_install


ROOT = Path(__file__).resolve().parents[1]


class IconTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.data = self.home / "data"
        self.enterContext(patch.dict(os.environ, HOME=str(self.home), XDG_DATA_HOME=str(self.data),
                                     XDG_STATE_HOME=str(self.home / "state"),
                                     OMARCHY_PATH=str(self.home / "stock")))
        self.enterContext(patch.object(user_install, "install_package"))
        _, self.app, self.links = user_install.install_paths()
        self.icons = self.home / ".config/omarchy/icons"
        self.png = self.data / "icons/hicolor/512x512/apps/disksee.png"

    def test_plain_install_and_existing_overrides(self):
        with patch("shutil.which", return_value=None):
            user_install.install(ROOT, self.app, self.links)
        self.assertFalse(self.icons.exists())
        self.assertEqual(self.png.read_bytes(), (ROOT / "assets/disksee-icon.png").read_bytes())
        override = self.icons / "arcade/disksee.svg"
        override.parent.mkdir(parents=True)
        override.write_text("custom")
        with patch("shutil.which", return_value="available"), patch.object(user_install, "refresh_icons"):
            user_install.install(ROOT, self.app, self.links)
            self.assertFalse(override.with_suffix(".svg.tpl").exists())
            user_install.uninstall(self.app, self.links)
        self.assertEqual(override.read_text(), "custom")

    @unittest.skipUnless(shutil.which("omarchy-theme-icon-palette"), "Omarchy icon renderer required")
    def test_native_theme_changes_and_removal(self):
        current = self.home / ".local/state/omarchy/current"
        palette = current / "theme/colors.toml"
        palette.parent.mkdir(parents=True)
        icon = self.data / "icons/hicolor/scalable/apps/disksee.svg"
        user_install.install(ROOT, self.app, self.links)
        self.assertFalse(icon.is_symlink())
        for name, mode, color in (("arcade", "dark", "#ff3344"), ("papercraft", "light", "#1133ee"),
                                  ("arcade", "dark", "#339977")):
            palette.write_text(f'mode = "{mode}"\nbackground = "#222222"\nforeground = "#eeeeee"\n'
                               f'accent = "{color}"\nicon_main = "{color}"\n')
            (current / "icons.name").write_text(name)
            revision = (current / "icons.revision").read_bytes()
            subprocess.run(["omarchy-theme-set-icons"], check=True)
            self.assertNotEqual(revision, (current / "icons.revision").read_bytes())
            self.assertEqual(ElementTree.parse(icon).getroot().get("viewBox"), "0 0 512 512")
            self.assertIn(color, icon.read_text())
            self.assertNotIn("{{", icon.read_text())
        palette.write_text("invalid")
        subprocess.run(["omarchy-theme-set-icons"], check=True)
        self.assertFalse(icon.is_symlink())
        self.assertTrue(self.png.is_file())
        user_install.uninstall(self.app, self.links)
        self.assertFalse(list(self.icons.glob("*/disksee*")))
