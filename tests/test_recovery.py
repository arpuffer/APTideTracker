"""Exercise scheduled recovery without touching NetworkManager or the panel."""
import datetime as dt
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from app import display, recovery, run_once, runtime, setup_wifi
from app import weather_tides_api as api


class RecoveryTests(unittest.TestCase):
    """Model separate invocations using only the files in a temporary directory."""

    def setUp(self):
        """Use fake credentials and block all external I/O."""
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(folder) / "config.json"
        self.enterContext(patch.object(runtime, "CONFIG_PATH", self.path))
        self.enterContext(patch.object(runtime, "LOG_DIR", Path(folder) / "logs"))
        config = json.loads(Path("config.example.json").read_text())
        config.update(latitude="45", longitude="-122", location_name="Home", dry_run=False,
                      noaa_station_id="0123", openweather_api_key="fixture-key")
        runtime.save_config(config)
        self.get = self.enterContext(patch.object(api.requests, "get"))
        self.nm = self.enterContext(patch.object(subprocess, "check_output", return_value="unknown"))
        self.panel = self.enterContext(patch.object(display, "write_panel"))
        self.setup = self.enterContext(patch.object(setup_wifi, "configure"))
        self.clock = self.enterContext(patch("time.time", return_value=1800000000))
        self.enterContext(patch("time.sleep"))
        self.enterContext(patch("sys.stderr"))

    def response(self, code, retry=None):
        """Supply a synthetic HTTP failure."""
        response = api.requests.Response()
        response.status_code = code
        response._content = b"{}"
        if retry:
            response.headers["Retry-After"] = retry
        return response

    def test_deadlines(self):
        """Keep an hourly credential failure separate from a rate-limited station."""
        self.get.side_effect = [self.response(401), self.response(429, "600"), self.response(503),
                                self.response(503), self.response(503)]
        run_once.run(scheduled=True)
        self.clock.return_value += 599
        run_once.run(scheduled=True)
        self.assertEqual(self.get.call_count, 2)
        self.panel.assert_called_once()
        self.clock.return_value += 1
        run_once.run(scheduled=True)
        self.assertEqual(self.get.call_count, 5)
        state = recovery.load(recovery.STATE)
        self.assertEqual(state["weather"]["due"], 1800003600)
        self.assertEqual(state["tides"]["due"], 1800000900)
        for name in (recovery.STATE, recovery.CACHE):
            path = self.path.with_name(name)
            self.assertNotIn("fixture-key", path.read_text())
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_credentials(self):
        """Require another rejection after twelve hours before entering setup."""
        self.get.return_value = self.response(403)
        run_once.run(scheduled=True)
        self.clock.return_value += 11 * 3600
        run_once.run(scheduled=True)
        self.setup.assert_not_called()
        self.clock.return_value += 3600
        run_once.run(scheduled=True)
        self.setup.assert_called_once_with(True)

    def test_outage(self):
        """A long provider outage cannot count toward a new credential failure."""
        self.get.return_value = self.response(503)
        run_once.run(scheduled=True)
        self.clock.return_value += 13 * 3600
        run_once.run(scheduled=True)
        self.setup.assert_not_called()
        self.assertEqual(recovery.load(recovery.STATE)["weather"]["due"], self.clock() + 1800)
        self.get.return_value = self.response(401)
        self.clock.return_value += 1800
        run_once.run(scheduled=True)
        self.setup.assert_not_called()

    def test_wifi(self):
        """Try reconnecting before a persistent disconnect can trigger setup."""
        self.nm.side_effect = ["30 (disconnected)", subprocess.TimeoutExpired("nmcli", 25)] * 3
        run_once.run(scheduled=True)
        self.assertEqual(self.nm.call_args.args[0][-3:], ["device", "connect", "wlan0"])
        self.get.assert_not_called()
        self.clock.return_value += 43200
        run_once.run(scheduled=True)
        self.setup.assert_called_once_with(True)

    def test_internet(self):
        """Require transport failures as well as limited network connectivity."""
        self.nm.return_value = "limited"
        self.get.side_effect = api.requests.Timeout()
        run_once.run(scheduled=True)
        self.clock.return_value += 43200
        run_once.run(scheduled=True)
        self.setup.assert_called_once_with(True)

    def test_expiry(self):
        """Invalidate snapshots after six hours, midnight or a change of units."""
        noon = dt.datetime(2026, 3, 4, 12).astimezone()
        entry = dict(time=noon.timestamp(), data=[[], [], []])
        self.assertIsNotNone(recovery.restore("tides", entry, noon))
        self.assertIsNone(recovery.restore("tides", entry, noon + dt.timedelta(hours=6)))
        entry["time"] = noon.replace(hour=23).timestamp()
        self.assertIsNone(recovery.restore("tides", entry, noon + dt.timedelta(hours=12)))
        recovery.save(recovery.CACHE, dict(identity=["45", "-122", "metric", "0123"], tides=entry))
        self.get.return_value = self.response(503)
        run_once.run(scheduled=True)
        self.assertNotIn("tides", recovery.load(recovery.CACHE))
