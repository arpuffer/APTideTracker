"""Purge tests with a staged filesystem and simulated system commands."""
import fcntl
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

import maintenance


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

    @patch("maintenance.subprocess.run")
    @patch("maintenance.subprocess.check_output")
    def test_legacy(self, output, run):
        """Delete loaded and orphaned duplicates while keeping unrelated profiles."""
        self.assertTrue((self.app / "uninstall.sh").is_file())
        logs = self.root / "var/log/aptidetracker"
        self.assertEqual(logs.stat().st_mode & 0o777, 0o700)
        self.assertTrue((self.app / "api_log.py").is_file())
        (logs / "api-errors.log.1").touch()
        uid, home = self.profile("etc", "TideTracker-Home")
        _, other = self.profile("etc", "Unrelated")
        _, duplicate = self.profile("etc", "TideTracker-Home")
        _, hotspot = self.profile("run", "TideTracker-Setup")
        output.return_value = uid + "\n"
        maintenance.purge(self.root)
        run.assert_called_once_with(["nmcli", "connection", "delete", "uuid", uid], check=True)
        for path in (self.settings, self.app, self.launcher, home, duplicate, hotspot, logs):
            self.assertFalse(path.exists())
        self.assertTrue(other.exists())
        maintenance.purge(self.root)
        run.assert_called_once()

    @patch("maintenance.subprocess.run")
    @patch("maintenance.subprocess.check_output")
    def test_packages(self, output, run):
        """Record only additions and preserve history across a reinstall."""
        before = {"old:armhf"}
        after = before | {"new:armhf", "extra:all"}
        with patch.object(maintenance, "installed", side_effect=[before, after, after, after, after]):
            maintenance.install_packages(self.settings)
            maintenance.install_packages(self.settings)
            self.assertEqual(maintenance.recorded(self.settings), after - before)
            output.return_value = "Purg new\nPurg extra\n"
            maintenance.purge(self.root)
        run.assert_called_with(["apt-get", "purge", "extra:all", "new:armhf"], check=True)

    @patch("maintenance.subprocess.run")
    @patch("maintenance.subprocess.check_output")
    def test_shared(self, output, run):
        """Refuse collateral package removal and allow explicit package retention."""
        (self.settings / "added-packages").write_text("new:armhf\n")
        output.side_effect = ["new:armhf installed\n", "Remv other\nPurg new\n"]
        with self.assertRaises(SystemExit):
            maintenance.purge(self.root)
        self.assertTrue(self.launcher.exists())
        maintenance.purge(self.root, keep_packages=True)
        run.assert_not_called()
        self.assertFalse(self.app.exists())

    def test_running(self):
        """Refuse to race the tracker or setup."""
        fd = os.open(self.settings, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX)
        with self.assertRaises(SystemExit):
            maintenance.purge(self.root)
        self.assertTrue(self.app.exists())
