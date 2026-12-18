import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import install


class PackageTests(unittest.TestCase):
    def test_only_what_is_missing(self):
        self.assertEqual(install.missing("apt-get", have=lambda thing: thing != "adb"), ["adb"])
        self.assertEqual(install.missing("pacman", have=lambda thing: True), [])

    def test_no_camera_leaves_the_module_alone(self):
        packages = install.missing("zypper", have=lambda thing: False, camera=False)
        self.assertNotIn("v4l2loopback-kmp-default", packages)
        self.assertIn("ffmpeg", packages)

    def test_every_package_manager_has_a_command_and_the_tools(self):
        self.assertEqual(set(install.COMMANDS), set(install.PACKAGES))
        for packages in install.PACKAGES.values():
            self.assertLessEqual({"adb", "ffmpeg", "setpriv", "module"}, set(packages))


class CameraSettingsTests(unittest.TestCase):
    def test_existing_options_are_found(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            (folder / "a.conf").write_text("# options v4l2loopback video_nr=1\noptions other x=1\n", encoding="utf-8")
            self.assertIsNone(install.camera_settings([folder, folder / "absent"]))
            (folder / "b.conf").write_text("options v4l2loopback video_nr=10\n", encoding="utf-8")
            self.assertEqual(install.camera_settings([folder]), folder / "b.conf")


class BootTests(unittest.TestCase):
    def test_module_listed_in_modules_load(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            (folder / "a.conf").write_text("# v4l2loopback-dc\nuinput\n", encoding="utf-8")
            self.assertFalse(install.loaded_at_boot([folder, folder / "absent"]))
            (folder / "b.conf").write_text("v4l2loopback\n", encoding="utf-8")
            self.assertTrue(install.loaded_at_boot([folder]))

    def test_only_the_missing_file_is_written(self):
        for existing, boot, expected in ((None, False, [install.OPTIONS_FILE, install.BOOT_FILE]),
                                         (Path("own.conf"), False, [install.BOOT_FILE]),
                                         (Path("own.conf"), True, [])):
            written = []
            with mock.patch.object(install, "camera_settings", lambda: existing), \
                    mock.patch.object(install, "loaded_at_boot", lambda: boot), \
                    mock.patch.object(install, "as_root", lambda command, **_: written.append(Path(command[-1]))), \
                    mock.patch.object(install.Path, "exists", lambda path: True), \
                    mock.patch("builtins.print"):
                install.set_up_camera()
            self.assertEqual(written, expected)


class CopyTests(unittest.TestCase):
    def test_application_launcher_and_menu_entry(self):
        with tempfile.TemporaryDirectory() as root:
            source, target = Path(root) / "source", Path(root) / "with space"
            (source / "camdeck").mkdir(parents=True)
            (source / "camdeck" / "__main__.py").write_text("def main():\n    return 7\n", encoding="utf-8")
            (source / "camdeck" / "icon.svg").write_text("<svg/>", encoding="utf-8")
            (source / "build" / "server").mkdir(parents=True)
            (source / "build" / "server" / "scrcpy-server").write_bytes(b"jar")
            app, launcher, entry = target / "app", target / "bin" / "camdeck", target / "camdeck.desktop"
            install.copy_application(source, app, launcher, entry)
            self.assertTrue((app / "app" / "build" / "server" / "scrcpy-server").is_file())
            self.assertIn(f'Exec="{launcher}"\n', entry.read_text(encoding="utf-8"))
            icon = app / "app" / "camdeck" / "icon.svg"
            self.assertTrue(icon.is_file())
            self.assertIn(f"Icon={icon}\n", entry.read_text(encoding="utf-8"))
            (app / "venv" / "bin").mkdir(parents=True)
            (app / "venv" / "bin" / "python").symlink_to(sys.executable)
            self.assertEqual(subprocess.run([launcher], cwd=root).returncode, 7)


if __name__ == "__main__":
    unittest.main()
