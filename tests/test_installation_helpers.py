"""Purge tests with a staged filesystem and simulated system commands."""
import fcntl
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from scripts import installation_helpers


class PurgeTests(unittest.TestCase):
    """Never call live NetworkManager or APT."""

    def setUp(self):
        """Create a private installation with the real staging path."""
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.settings = self.root / "etc/aptidetracker"
        self.app = self.root / "opt/aptidetracker"
        self.launcher = self.root / "usr/local/bin/aptidetracker"
        subprocess.run(["./install.sh", "--stage", temp.name], check=True)

    def profile(self, base, name):
        """Return a synthetic keyfile with no Wi-Fi secrets."""
        directory = self.root / base / "NetworkManager/system-connections"
        directory.mkdir(parents=True, exist_ok=True)
        uid = str(uuid4())
        path = directory / f"tide-{uid}.nmconnection"
        path.write_text(f"[connection]\nid={name}\nuuid={uid}\n")
        return uid, path

    @patch("scripts.installation_helpers.subprocess.run")
    @patch("scripts.installation_helpers.subprocess.check_output")
    def test_legacy(self, output, run):
        """Delete loaded and orphaned duplicates while keeping unrelated profiles."""
        self.assertTrue((self.app / "uninstall.sh").is_file())
        logs = self.root / "var/log/aptidetracker"
        self.assertEqual(logs.stat().st_mode & 0o777, 0o700)
        self.assertTrue((self.app / "app/api_log.py").is_file())
        (logs / "api-errors.log.1").touch()
        uid, home = self.profile("etc", "TideTracker-Home")
        _, other = self.profile("etc", "Unrelated")
        _, duplicate = self.profile("etc", "TideTracker-Home")
        _, hotspot = self.profile("run", "TideTracker-Setup")
        output.return_value = uid + "\n"
        installation_helpers.purge(self.root)
        run.assert_called_once_with(["nmcli", "connection", "delete", "uuid", uid], check=True)
        for path in (self.settings, self.app, self.launcher, home, duplicate, hotspot, logs):
            self.assertFalse(path.exists())
        self.assertTrue(other.exists())
        installation_helpers.purge(self.root)
        run.assert_called_once()

    @patch("scripts.installation_helpers.subprocess.run")
    @patch("scripts.installation_helpers.subprocess.check_output")
    def test_packages(self, output, run):
        """Record only additions and preserve history across a reinstall."""
        after = {p + ":armhf" for p in installation_helpers.PACKAGES} | {"extra:all"}
        before = after - {"iw:armhf", "extra:all"}
        with patch.object(installation_helpers, "installed", side_effect=[before, before, after, after, after]):
            installation_helpers.install_packages(self.settings)
            installation_helpers.install_packages(self.settings)
            self.assertEqual(installation_helpers.recorded(self.settings), after - before)
            self.assertEqual(run.call_count, 2)
            run.assert_called_with(["apt-get", "install", "-y", "iw"], check=True)
            output.return_value = "Purg iw\nPurg extra\n"
            installation_helpers.purge(self.root)
        run.assert_called_with(["apt-get", "purge", "extra:all", "iw:armhf"], check=True)

    @patch("scripts.installation_helpers.subprocess.run")
    @patch("scripts.installation_helpers.subprocess.check_output")
    def test_shared(self, output, run):
        """Refuse collateral package removal and allow explicit package retention."""
        (self.settings / "added-packages").write_text("new:armhf\n")
        output.side_effect = ["new:armhf installed\n", "Remv other\nPurg new\n"]
        with self.assertRaises(SystemExit):
            installation_helpers.purge(self.root)
        self.assertTrue(self.launcher.exists())
        installation_helpers.purge(self.root, keep_packages=True)
        run.assert_not_called()
        self.assertFalse(self.app.exists())

    def test_running(self):
        """Refuse to race the tracker or setup."""
        fd = os.open(self.settings, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX)
        with self.assertRaises(SystemExit):
            installation_helpers.purge(self.root)
        with self.assertRaises(SystemExit):
            installation_helpers.install(self.root, Path.cwd(), staged=True)
        self.assertTrue(self.app.exists())

    def test_packaged_commands(self):
        """Verify package commands after upgrading from a flat installation."""
        modules = ("api_log", "runtime", "run_once", "setup_wifi", "tide_tracker", "weather_tides_api")
        for name in modules:
            (self.app / f"{name}.py").touch()
        subprocess.run(["./install.sh", "--stage", str(self.root)], check=True)
        for name in modules:
            self.assertFalse((self.app / f"{name}.py").exists())
            self.assertTrue((self.app / "app" / f"{name}.py").is_file())
        for name in ("setup_wifi", "run_once"):
            result = subprocess.run([sys.executable, "-BEs", "-m", f"app.{name}", "--help"],
                                    cwd=self.app, capture_output=True, text=True, check=True)
            self.assertIn("usage:", result.stdout)
        subprocess.run([sys.executable, "-BEs", "-c", """
import sys
from pathlib import Path
from app import runtime, weather_tides_api, tide_tracker
assert runtime.PROJECT_ROOT == Path.cwd()
assert (runtime.ICON_DIR / "01d.png").is_file()
assert "lib.waveshare_epd.epdconfig" not in sys.modules
"""], cwd=self.app, check=True)

    def test_rollback(self):
        """A late write failure must restore earlier files and keep settings."""
        runtime = self.app / "app/runtime.py"
        runtime.write_text("# old version")
        config = self.settings / "config.json"
        config.write_text('{"custom": 42}')
        replace = os.replace

        def fail_launcher(src, dst):
            """Fail publication once, allowing restoration."""
            if dst == self.launcher and Path(src).name == "new":
                raise OSError("simulated write failure")
            replace(src, dst)

        with patch.object(os, "replace", fail_launcher), self.assertRaises(OSError):
            installation_helpers.install(self.root, Path.cwd(), staged=True)
        self.assertEqual(runtime.read_text(), "# old version")
        self.assertEqual(config.read_text(), '{"custom": 42}')
        self.assertTrue(self.launcher.is_file())
        self.assertFalse(list(self.root.rglob("previous")))

    def test_invalid_settings(self):
        """Refuse damaged or redirected settings before publishing."""
        config = self.settings / "config.json"
        config.write_text("{")
        with self.assertRaises(SystemExit):
            installation_helpers.install(self.root, Path.cwd(), staged=True)
        self.assertEqual(config.read_text(), "{")
        config.unlink()
        config.symlink_to(self.root / "outside")
        with self.assertRaises(SystemExit):
            installation_helpers.install(self.root, Path.cwd(), staged=True)
        self.assertFalse(config.exists())

    @patch("scripts.installation_helpers.subprocess.run")
    def test_partial_install(self, run):
        """Remember dependencies added before an APT failure."""
        run.side_effect = [None, subprocess.CalledProcessError(1, "apt-get")]
        with patch.object(installation_helpers, "installed", side_effect=[set(), set(), {"iw:armhf"}]):
            with self.assertRaises(subprocess.CalledProcessError):
                installation_helpers.install_packages(self.settings)
        self.assertEqual(installation_helpers.recorded(self.settings), {"iw:armhf"})

    def test_custom_unit(self):
        """Refuse to replace an unrelated timer and leave it intact on purge."""
        timer = self.root / "etc/systemd/system/aptidetracker.timer"
        timer.write_text("# custom")
        with self.assertRaisesRegex(SystemExit, "systemd unit"):
            installation_helpers.install(self.root, Path.cwd(), staged=True)
        installation_helpers.purge(self.root, staged=True)
        self.assertEqual(timer.read_text(), "# custom")

    def test_staged_purge(self):
        """The installed copy can remove a test tree without calling host tools."""
        _, home = self.profile("etc", "TideTracker-Home")
        (self.settings / "added-packages").write_text("iw:armhf\n")
        units = [self.root / unit for unit in installation_helpers.UNITS]
        self.assertTrue(all(path.is_file() for path in units))
        subprocess.run([self.app / "uninstall.sh", "--purge", "--stage", self.root], check=True)
        for path in (home, self.app, self.launcher, self.settings, *units):
            self.assertFalse(path.exists())

    @patch("scripts.installation_helpers.install_packages")
    @patch("scripts.installation_helpers.shutil.which", return_value="/usr/bin/raspi-config")
    @patch("scripts.installation_helpers.subprocess.run")
    def test_spi(self, run, which, packages):
        """Enable missing SPI and request a reboot only if still unavailable."""
        run.return_value.returncode = 0
        with patch.object(Path, "exists", return_value=False):
            self.assertTrue(installation_helpers.prepare_pi(self.settings))
        run.assert_called_with(["raspi-config", "nonint", "do_spi", "0"], check=True)
        run.reset_mock()
        with patch.object(Path, "exists", return_value=True):
            self.assertFalse(installation_helpers.prepare_pi(self.settings))
        self.assertEqual(run.call_count, 2)
