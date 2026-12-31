"""Offline checks using temporary configuration, synthetic data and no GPIO."""
import configparser
import datetime as dt
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import run_once
import runtime
import setup_wifi as setup
import tide_tracker as tracker
import weather_tides_api as api


class OneShotTests(unittest.TestCase):
    """Exercise installed behavior without changing Wi-Fi or using real secrets."""

    def setUp(self):
        """Redirect every config read and write to a private fixture."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "config.json"
        logs = patch.object(api.api_log, "DIRECTORY", self.path.parent / "logs")
        logs.start()
        self.addCleanup(logs.stop)
        for module in (runtime, setup):
            override = patch.object(module, "CONFIG", self.path)
            override.start()
            self.addCleanup(override.stop)
        self.data = dict(latitude="45", longitude="-123", location_name="Sample",
                         noaa_station_id="00123", noaa_user_agent="Test",
                         units="metric", openweather_api_key="fixture-only")
        self.form = dict(self.data, ssid="Sample", password="test-only")

    def test_settings(self):
        """Keep secrets, extra keys and leading zeroes out of harm's way."""
        old = dict(self.data, dry_run=True, extra=7)
        form = dict(self.form, openweather_api_key="")
        self.assertEqual(setup.validate(form, old)[2], old)
        html = setup.page(old, "token")
        self.assertNotIn(old[setup.KEY], html)
        self.assertNotIn("dry_run", html)
        for change in (dict(latitude="91"), dict(longitude="nan"), dict(password="bad")):
            with self.assertRaises(ValueError):
                setup.validate(dict(form, **change), old)
        with self.assertRaises(ValueError):
            setup.validate(form, {})

    def test_entry(self):
        """Setup once, skip on next invocation and allow explicit reconfiguration."""
        with patch.object(setup, "configure", side_effect=lambda display: setup.save_config(self.data)) as configure, \
                patch.object(tracker, "main", return_value=0) as refresh:
            self.assertEqual(run_once.run(), 0)
            configure.assert_called_once_with(True)
            run_once.run()
            self.assertEqual(configure.call_count, 1)
            run_once.run(True, True)
            configure.assert_called_with(False)
            self.assertEqual(refresh.call_count, 3)
            with runtime.exclusive(), self.assertRaises(SystemExit):
                run_once.run()
            self.path.write_text("{")
            with self.assertRaises(ValueError):
                run_once.run()
            self.assertEqual(self.path.read_text(), "{")

    def test_retry(self):
        """A rejected network must leave the previous settings intact until success."""
        setup.save_config({"extra": 5})
        server = MagicMock()
        def submit(portal, password):
            """Simulate two valid form submissions."""
            self.assertEqual(runtime.read_config(), {"extra": 5})
            portal.result = setup.validate(self.form, portal.data)

        def network(*args):
            """Fail only the first activation of a home profile."""
            if args[-1] == "bad":
                raise subprocess.CalledProcessError(1, "nmcli")

        mask = os.umask(0o077)
        self.addCleanup(os.umask, mask)
        with patch.object(os, "geteuid", return_value=0), patch.object(setup.shutil, "which", return_value="iw"), \
                patch.object(setup, "Portal", return_value=server), patch.object(setup, "display"), \
                patch.object(setup, "serve_setup", side_effect=submit), patch.object(setup.time, "sleep"), \
                patch.object(setup, "profile", side_effect=[("ap",), ("bad",), ("good",)]), \
                patch.object(setup, "nm", side_effect=network), patch.object(setup, "remove_profile") as remove:
            setup.configure(True)
            self.assertEqual([c.args[0][0] for c in remove.call_args_list], ["bad", "ap"])
        self.assertEqual(runtime.read_config(), dict(self.data, extra=5))

    def test_refresh(self):
        """Exercise real drawing in memory and verify requests and failure exits."""
        setup.save_config(self.data)
        today = dt.date.today().isoformat()
        conditions = dict(temp=11, feels_like=10, wind_speed=5,
                          weather=[dict(icon="01d", description="clear")])
        day = dict(conditions, temp=dict(min=2, max=11), pop=0.3)
        forecast = dict(current=conditions, daily=[day]*3)
        now = dt.datetime.now(dt.timezone.utc)

        def sample(hours, value):
            """Make a timestamped NOAA sample relative to the refresh."""
            return dict(t=(now + dt.timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M"), v=value)

        levels = dict(data=[sample(-5, "-1"), sample(-1, "1")])
        predictions = dict(predictions=[sample(1, "1"), sample(17, "0")])
        tides = dict(predictions=[dict(t=today+" 02:30", type="H")])
        with patch.object(api.requests, "get") as get, patch.object(tracker, "write_panel") as write:
            get.return_value = api.requests.Response()
            get.return_value._content = b'{}'
            get.return_value.status_code = 200
            get.return_value.json = MagicMock(side_effect=[forecast, levels, predictions, tides])
            self.assertEqual(run_once.run(), 0)
            image = write.call_args.args[0]
            self.assertEqual(image.size, (800, 480))
            # The last observation is an hour old. NOW must still be at 25%.
            self.assertEqual(image.getpixel((355, 296)), 0)
            self.assertNotEqual(image.getpixel((355, 304)), 0)
            self.assertEqual(image.getpixel((355, 448)), 0)
            past, future = [call.kwargs["params"] for call in get.call_args_list[1:3]]
            self.assertEqual(past["product"], "water_level")
            self.assertEqual(future["product"], "predictions")
            self.assertEqual(future["interval"], "6")
            self.assertEqual(past["end_date"], future["begin_date"])
            for params, hours in ((past, 6), (future, 18)):
                self.assertEqual(params["time_zone"], "gmt")
                start, end = [dt.datetime.strptime(params[key], "%Y%m%d %H:%M")
                              for key in ("begin_date", "end_date")]
                self.assertEqual(end - start, dt.timedelta(hours=hours))
            self.assertEqual(get.call_args.kwargs["headers"]["User-Agent"], "Test")
            self.assertEqual(get.call_args.kwargs["params"]["station"], "00123")
            self.assertEqual(get.call_args.kwargs["params"]["units"], "metric")
            for responses in ([{}], [forecast, {}], [forecast, levels, {}],
                              [forecast, levels, predictions, {}]):
                get.return_value.json.side_effect = responses
                self.assertEqual(run_once.run(), 1)
            self.assertEqual(write.call_count, 5)

    def test_install(self):
        """Stage twice and confirm private config persists through installation."""
        args = ["./install.sh", "--stage", str(self.path.parent)]
        subprocess.run(args, check=True)
        config = self.path.parent / "etc/aptidetracker/config.json"
        self.assertEqual(json.loads(config.read_text()), {})
        self.assertEqual(config.stat().st_mode & 0o777, 0o600)
        config.write_text('{"extra": 5}')
        subprocess.run(args, check=True)
        self.assertEqual(json.loads(config.read_text()), {"extra": 5})
        self.assertFalse((self.path.parent / "opt/aptidetracker/config.json").exists())

    def test_clients(self):
        """Keep the first phone until it disconnects and ignore pending clients."""
        a, b = "00:00:00:00:00:01", "00:00:00:00:00:02"
        with patch.object(subprocess, "check_output") as stations:
            stations.return_value = f"Station {a}\n authorized: no\n"
            self.assertIsNone(setup.connected_device(None))
            stations.return_value = f"Station {b}\nStation {a}\n"
            self.assertEqual(setup.connected_device(None), b)
            self.assertEqual(setup.connected_device(a), a)
            stations.return_value = ""
            self.assertIsNone(setup.connected_device(a))

    def test_panel(self):
        """A failed transfer still puts an initialized panel to sleep."""
        driver = MagicMock()
        panel = driver.epd7in5_V2.EPD.return_value
        panel.init_fast.return_value = 0
        panel.display.side_effect = OSError("test")
        with patch.dict("sys.modules", {"waveshare_epd": driver}), self.assertRaises(OSError):
            runtime.write_panel(None, fast=True)
        panel.sleep.assert_called_once()

    def test_http_failure(self):
        """Do not print the API key or reopen setup when the service rejects it."""
        setup.save_config(self.data)
        with patch.object(api.requests, "get") as get, patch.object(setup, "configure") as configure, \
                patch.object(tracker, "write_panel"), patch("sys.stderr") as errors:
            get.return_value = api.requests.Response()
            get.return_value._content = b'{}'
            get.return_value.status_code = 401
            self.assertEqual(run_once.run(), 1)
            configure.assert_not_called()
            self.assertNotIn(self.data[setup.KEY], str(errors.write.call_args_list))
            self.assertIn("401", str(errors.write.call_args_list))

    def test_hotspot_pmf(self):
        """Disable PMF only for setup while retaining WPA2 on both profiles."""
        for hotspot in (True, False):
            with patch.object(setup, "Path", return_value=self.path.parent), patch.object(setup, "nm"):
                _, path = setup.profile("Sample", "test-only", hotspot=hotspot)
            profile = configparser.ConfigParser()
            profile.read(path)
            security = profile["wifi-security"]
            self.assertEqual(security.get("pmf"), "1" if hotspot else None)
            self.assertEqual(security["key-mgmt"], "wpa-psk")
            self.assertEqual(security["proto"], "rsn;")
