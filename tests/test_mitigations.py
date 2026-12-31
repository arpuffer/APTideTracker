"""Exercise the watchdog in temporary directories without live system access."""
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import install_mitigations as wifi
from scripts import installation_helpers


class WatchdogTests(unittest.TestCase):
    """Run shell logic with fake network, log and sleep commands."""

    def setUp(self):
        """Build a disposable Pi filesystem."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.check = self.root / wifi.CHECK
        self.job = self.root / wifi.JOB
        self.job.parent.mkdir(parents=True)
        wifi.publish(self.check, wifi.SCRIPT)

    def simulate(self, status, profile="Home", second="Home"):
        """Return commands executed by the actual generated check."""
        for name, body in {
            "ping": f"exit {status}",
            "sleep": "exit 0",
            "logger": "exit 0",
            "nmcli": f'''if [ "$1" = "-g" ]; then
    if [ -e seen ]; then echo {second}; else echo {profile}; : > seen; fi
fi'''
        }.items():
            command = self.root / name
            command.write_text('#!/bin/sh\necho "' + name + ' $*" >> trace\n' + body + '\n')
            command.chmod(0o755)
        subprocess.run([self.check], env={"PATH": str(self.root)}, cwd=self.root, check=True)
        return (self.root / "trace").read_text()

    def test_connected(self):
        """A ping reply leaves the interface untouched."""
        self.assertNotIn("disconnect", self.simulate(0))

    def test_hotspot(self):
        """Avoid even pinging during provisioning."""
        self.assertNotIn("ping", self.simulate(1, "TideTracker-Setup"))

    def test_transition(self):
        """Avoid resetting a hotspot that appeared during the check."""
        self.assertNotIn("disconnect", self.simulate(1, second="TideTracker-Setup"))

    def test_outage(self):
        """Disconnect, wait, then reconnect once."""
        trace = self.simulate(1)
        self.assertIn("ping -c 2 -W 3 8.8.8.8", trace)
        self.assertLess(trace.index("device disconnect wlan0"), trace.index("sleep 2"))
        self.assertLess(trace.index("sleep 2"), trace.index("device connect wlan0"))

    @patch("scripts.install_mitigations.subprocess.run")
    def test_install_purge(self, run):
        """Repeat installation and purge without creating duplicate jobs."""
        run.return_value = subprocess.CompletedProcess([], 0, "", "")
        self.check.unlink()
        for _ in range(2):
            wifi.install(self.root, "sagatide")
        self.assertEqual(self.job.read_text(), wifi.schedule("sagatide"))
        self.assertEqual(self.job.stat().st_mode & 0o777, 0o644)
        installation_helpers.purge(self.root)
        self.assertFalse(self.job.exists())
        self.assertFalse(self.check.exists())

    @patch("scripts.install_mitigations.subprocess.run")
    def test_existing(self, run):
        """Respect external schedules and custom script content."""
        run.return_value = subprocess.CompletedProcess([], 0, f"0 * * * * /{wifi.CHECK}", "")
        wifi.install(self.root, "sagatide")
        self.assertFalse(self.job.exists())
        self.check.write_text("custom")
        with self.assertRaises(SystemExit):
            wifi.install(self.root, "sagatide")
        wifi.remove(self.root)
        self.assertEqual(self.check.read_text(), "custom")

    def test_default(self):
        """Preview uses root without touching the Pi."""
        with patch("sys.argv", ["install_mitigations.py", "--dry-run"]), patch("builtins.print") as out:
            wifi.main()
            out.assert_called_once_with(wifi.schedule("root"), end="")
