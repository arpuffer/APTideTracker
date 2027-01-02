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

from app import display, errors, location, run_once, runtime
from app import setup_wifi as setup
from app import tide_tracker as tracker
from app import weather_tides_api as api


class OneShotTests(unittest.TestCase):
    """Exercise installed behavior without changing Wi-Fi or using real secrets."""

    def setUp(self):
        """Redirect every config read and write to a private fixture."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "config.json"
        self.enterContext(patch.object(runtime, "LOG_DIR", self.path.parent / "logs"))
        self.enterContext(patch.object(runtime, "CONFIG_PATH", self.path))
        self.data = dict(latitude="45", longitude="-123", location_name="Sample",
                         noaa_station_id="00123", noaa_user_agent="Test",
                         units="metric", openweather_api_key="fixture-only")
        self.form = dict(self.data, ssid="Sample", password="test-only")
        del self.form["location_name"], self.form["noaa_station_id"]

    def test_settings(self):
        """Keep secrets, extra keys and leading zeroes out of harm's way."""
        old = dict(self.data, dry_run=True, extra=7)
        form = dict(self.form, openweather_api_key="")
        self.assertEqual(setup.validate(form, old)[2], old)
        html = setup.page(old, "token")
        self.assertNotIn(old[setup.KEY], html)
        self.assertNotIn("dry_run", html)
        for key in ("location_name", "noaa_station_id"):
            self.assertNotIn(key, html)
            self.assertNotIn(old[key], html)
            self.assertNotIn(key, setup.settings(self.form, {}))
            self.assertNotIn(key, setup.settings(dict(self.form, latitude="46"), old))
        for change in (dict(latitude="91"), dict(longitude="nan"), dict(password="bad")):
            with self.assertRaises(ValueError):
                setup.validate(dict(form, **change), old)
        with self.assertRaises(ValueError):
            setup.validate(form, {})

    def test_user_agent_hint(self):
        """Suggest the example format without replacing the saved user agent."""
        for value in ("", "MyTracker/2.0"):
            html = setup.page({"noaa_user_agent": value}, "token")
            field = html.split('name="noaa_user_agent"', 1)[1].split(">", 1)[0]
            self.assertIn('placeholder="TideTracker (you@email.com)"', field)
            self.assertIn(f'value="{value}"', field)

    def test_coordinate_inputs(self):
        """Keep the offline form examples and range limits valid on the server."""
        html = setup.page({}, "token")
        form = dict(self.form, latitude="47.6062", longitude="-122.3321")
        self.assertEqual(setup.validate(form, {})[2]["longitude"], "-122.3321")
        for name, limit in (("latitude", 90), ("longitude", 180)):
            field = html.split(f'<input name="{name}" ', 1)[1].split(">", 1)[0]
            self.assertIn('type="number" step="any"', field)
            self.assertIn(f'min="-{limit}" max="{limit}"', field)
            self.assertIn(f'placeholder="{form[name]}"', field)
            with self.assertRaises(ValueError):
                setup.validate({**form, name: str(-limit - 1)}, {})

    def test_auto_location(self):
        """Resolve blanks after onboarding, exclude unsuitable gauges and reuse results."""
        form = dict(self.form, latitude="50", longitude="179.9", openweather_api_key="")
        config = setup.validate(form, dict(self.data, extra=42, dry_run=True))[2]
        self.assertFalse(run_once.needs_setup(config))
        runtime.save_config(config)
        gauges = {"stations": [{"id": uid} for uid in ("001", "002", "003", "004")]}
        predictions = {"stations": [
            dict(id="001", type="R", lat=50, lng=179),
            dict(id="002", type="S", lat=50, lng=179.9),
            dict(id="003", type="R", lat=50, lng=-179.9),
            dict(id="004", type="R", lat="nan", lng=179.9),
            dict(id="005", type="R", lat=50, lng=179.9)]}
        with patch.object(api.requests, "get") as get:
            get.return_value.status_code = 200
            get.return_value.json.side_effect = [[{"name": "Harbor"}], gauges, predictions]
            resolved = location.resolve(config)
            self.assertEqual(resolved["location_name"], "Harbor")
            self.assertEqual(resolved["noaa_station_id"], "003")
            self.assertEqual(resolved["extra"], 42)
            self.assertTrue(resolved["dry_run"])
            self.assertEqual(location.resolve(runtime.read_config()), resolved)
            self.assertEqual(get.call_count, 3)
            self.assertEqual(get.call_args_list[0].kwargs["params"]["lon"], "179.9")
            for request in get.call_args_list[1:]:
                self.assertNotIn("appid", request.kwargs["params"])
                self.assertEqual(request.kwargs["headers"]["User-Agent"], "Test")
            moved = dict(resolved, longitude="179", location_name="Home")
            get.return_value.json.side_effect = [gauges, predictions]
            result = location.resolve(moved)
            self.assertEqual(result["noaa_station_id"], "001")
            self.assertEqual(result["location_name"], "Home")
            self.assertEqual(get.call_count, 5)

    def test_lookup_failure(self):
        """A bad lookup shows an error, keeps Wi-Fi and retries on the next refresh."""
        config = dict(self.data, location_name="", noaa_station_id="")
        runtime.save_config(config)
        with patch.object(api.requests, "get") as get, patch.object(display, "write_panel") as write, \
                patch.object(setup, "configure") as configure:
            get.return_value = api.requests.Response()
            get.return_value.status_code = 200
            get.return_value._content = b'[]'
            self.assertEqual(run_once.run(), 1)
            self.assertNotIn(config[setup.KEY], (runtime.LOG_DIR / "api-errors.log").read_text())
            get.return_value.json = MagicMock(side_effect=[[{"name": "Harbor"}], {}, {"stations": []}])
            self.assertEqual(run_once.run(), 1)
            self.assertEqual(runtime.read_config()["location_name"], "Harbor")
            self.assertFalse(runtime.read_config()["noaa_station_id"])
            self.assertEqual(write.call_count, 1)
            configure.assert_not_called()

    def test_entry(self):
        """Setup once, skip on next invocation and allow explicit reconfiguration."""
        with patch.object(setup, "configure", side_effect=lambda display: runtime.save_config(self.data)) as configure, \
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
            with self.assertRaises(errors.ConfigurationError):
                run_once.run()
            self.assertEqual(self.path.read_text(), "{")

    def test_retry(self):
        """A rejected network must leave the previous settings intact until success."""
        runtime.save_config({"extra": 5})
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
        self.assertEqual(runtime.read_config(), setup.settings(self.form, {"extra": 5}))

    def test_refresh(self):
        """Exercise real drawing in memory and verify requests and failure exits."""
        runtime.save_config(self.data)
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
        with patch.object(api.requests, "get") as get, patch.object(display, "write_panel") as write:
            get.return_value = api.requests.Response()
            get.return_value._content = b'{}'
            get.return_value.status_code = 200
            get.return_value.json = MagicMock(side_effect=[forecast, levels, predictions, tides])
            self.assertEqual(run_once.run(), 0)
            image = write.call_args.args[0]
            self.assertEqual(image.size, (800, 480))
            # The last observation is an hour old. The marker must still be at 25%.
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
            for responses in ([{}, levels, predictions, tides], [forecast, {}], [forecast, levels, {}],
                              [forecast, levels, predictions, {}]):
                get.return_value.json.side_effect = responses
                self.assertEqual(run_once.run(), 1)
            self.assertEqual(write.call_count, 3)
            # Both cached halves remain usable and recover independently.
            get.return_value.json.side_effect = [{}, {}]
            with patch.object(tracker, "weather", wraps=tracker.weather) as weather, \
                    patch.object(tracker, "graph", wraps=tracker.graph) as graph:
                self.assertEqual(run_once.run(), 1)
                weather.assert_called_once()
                graph.assert_called_once()
            get.return_value.json.side_effect = [forecast, levels, predictions, tides]
            self.assertEqual(run_once.run(), 0)
            self.assertEqual(write.call_count, 5)

    def test_tides_without_weather(self):
        """Render NOAA data on a cold start with rejected weather credentials."""
        runtime.save_config(self.data)
        now = dt.datetime.now(dt.timezone.utc)
        points = [api.WaterLevel(now + dt.timedelta(minutes=i), i) for i in (-6, 0, 6)]
        rejected = api.requests.Response()
        rejected.status_code = 401
        rejected._content = b"{}"
        with (patch.object(api.requests, "get", return_value=rejected),
              patch.object(api, "chart_levels", side_effect=[points[:2], points[1:]]),
              patch.object(api, "tides", return_value=[api.TideEvent(dt.datetime.now(), "H")]),
              patch.object(display, "write_panel") as write,
              patch.object(tracker, "tide_table", wraps=tracker.tide_table) as table):
            self.assertEqual(run_once.run(), 1)
            table.assert_called_once()
            self.assertIsNone(table.call_args.args[2])
            self.assertEqual(write.call_args.args[0].getpixel((355, 448)), 0)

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
        panel.sleep.side_effect = RuntimeError("test cleanup failure")
        with patch.dict("sys.modules", {"lib.waveshare_epd": driver}):
            with self.assertRaises(errors.DisplayError) as raised:
                display.write_panel(display.blank_canvas(), fast=True)
        self.assertIs(raised.exception.__cause__, panel.display.side_effect)
        panel.sleep.assert_called_once()

    def test_http_failure(self):
        """Do not print the API key or reopen setup when the service rejects it."""
        runtime.save_config(self.data)
        with patch.object(api.requests, "get") as get, patch.object(setup, "configure") as configure, \
                patch.object(display, "write_panel"), patch("sys.stderr") as errors:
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

    def test_setup_screens(self):
        """Both QR states and the final clear use the shared monochrome canvas."""
        qr = MagicMock()
        qr.QRCode.return_value.make_image.return_value = tracker.Image.new("1", (41, 41), 0)
        with patch.dict("sys.modules", {"qrcode": qr}), patch.object(display, "write_panel") as write:
            setup.display("test-only")
            setup.display("test-only", "00:00:00:00:00:01")
            setup.display(None)
        self.assertEqual(write.call_count, 3)
        for call in write.call_args_list:
            image = call.args[0]
            self.assertEqual(image.size, (800, 480))
            self.assertEqual(image.mode, "1")
        self.assertEqual(image.getextrema(), (255, 255))
        payloads = [call.args[0] for call in qr.QRCode.return_value.add_data.call_args_list]
        self.assertEqual(payloads, ["WIFI:T:WPA;S:TideTracker-Setup;P:test-only;;",
                                    "http://10.42.0.1:8080/"])

    def test_refresh_modes(self):
        """The shared writer defaults to fast refresh and sleeps after either mode."""
        for options, method in (({}, "init_fast"), ({"fast": False}, "init")):
            with self.subTest(method=method):
                driver = MagicMock()
                panel = driver.epd7in5_V2.EPD.return_value
                getattr(panel, method).return_value = 0
                with patch.dict("sys.modules", {"lib.waveshare_epd": driver}):
                    display.write_panel(display.blank_canvas(), **options)
                getattr(panel, method).assert_called_once()
                panel.display.assert_called_once_with(panel.getbuffer.return_value)
                panel.sleep.assert_called_once()

    def test_solar_events(self):
        """Missing or unusable solar timestamps must not hide the weather."""
        current = dict(temp=10, feels_like=9, wind_speed=3, sunrise=1800000000,
                       weather=[dict(icon="01d", description="sunny")])
        day = dict(temp=dict(min=3, max=12), pop=0, weather=current["weather"])
        daily = [dict(day, sunset=1800043200), dict(day, sunrise=1800086400),
                 dict(day, sunrise="bad", sunset=10**100)]
        today, tomorrow, later = api.parse_weather(dict(current=current, daily=daily)).daily
        self.assertEqual(today.sunrise.timestamp(), 1800000000)
        self.assertEqual(today.sunset.timestamp(), 1800043200)
        self.assertEqual(tomorrow.sunrise.timestamp(), 1800086400)
        self.assertIsNone(tomorrow.sunset)
        self.assertIsNone(later.sunrise)
        self.assertIsNone(later.sunset)
        draw = tracker.ImageDraw.Draw(display.blank_canvas())
        self.enterContext(patch.object(draw, "text", wraps=draw.text))
        tracker.tide_table(draw, [], today)
        self.assertEqual(draw.text.call_args_list[-1].args[1],
                         dt.datetime.fromtimestamp(1800043200).strftime("%H:%M"))
        tracker.tide_table(draw, [], later)
        self.assertEqual(draw.text.call_args_list[-1].args[1], "--:--")

    def test_night_hatching(self):
        """Check both sides of midnight, the time-only badge and a gap in observations."""
        def at(day, hour):
            """Use fixed local dates and UTC samples like the live chart."""
            return dt.datetime(2026, 1, day, hour).astimezone(dt.timezone.utc)

        start, now, end = at(1, 10), at(1, 16), at(2, 10)
        daily = tuple(api.DailyForecast(0, 1, 0, "01d", at(i, 7), at(i, 18)) for i in (1, 2))
        observed = [api.WaterLevel(start, 0), api.WaterLevel(at(1, 15), 1)]
        predicted = [api.WaterLevel(now, 1), api.WaterLevel(end, 1)]
        image = display.blank_canvas()
        draw = tracker.ImageDraw.Draw(image)
        with patch.object(draw, "text", wraps=draw.text) as text:
            tracker.graph(draw, start, now, end, observed, predicted, daily)
            self.assertEqual(text.call_args.args[1], "16:00")
            self.assertEqual([call.args[1] for call in text.call_args_list[:2]], ["Observed", "Predicted"])
        # Dots repeat every six pixels, shifted by three on alternate rows.
        for x in (402, 528, 678):
            self.assertEqual(image.getpixel((x, 400)), 0)
            self.assertNotEqual(image.getpixel((x, 401)), 0)
            self.assertNotEqual(image.getpixel((x, 404)), 0)
            self.assertEqual(image.getpixel((x + 3, 404)), 0)
        for x in (390, 702):
            self.assertNotEqual(image.getpixel((x, 400)), 0, x)
        dark = tuple(api.DailyForecast(0, 1, 0, "01d", sunset=at(i, 12)) for i in (1, 2))
        tracker.graph(draw, start, now, end, observed, predicted, dark)
        self.assertEqual(image.getpixel((318, 400)), 0)
        self.assertNotEqual(image.getpixel((342, 400)), 0)

        # At 01:00 the observed window begins yesterday at 19:00.
        start, now, end = at(1, 19), at(2, 1), at(2, 19)
        daily = tuple(api.DailyForecast(0, 1, 0, "01d", at(i, 6), at(i, 21)) for i in (2, 3))
        image = display.blank_canvas()
        tracker.graph(tracker.ImageDraw.Draw(image), start, now, end,
                      [api.WaterLevel(start, 1), api.WaterLevel(now, 1)],
                      [api.WaterLevel(now, 1), api.WaterLevel(end, 0)], daily)
        self.assertNotEqual(image.getpixel((240, 400)), 0)
        self.assertEqual(image.getpixel((300, 400)), 0)

    def test_forecast_fields(self):
        """Keep weather values and the current icon separate from future icons."""
        current = dict(temp=-2, feels_like=-5, wind_speed=4,
                       weather=[dict(icon="01n", description="clear sky")])
        daily = [dict(temp=dict(min=-3, max=4), pop=0.25, weather=[dict(icon=icon)])
                 for icon in ("01d", "03d", "09d")]
        forecast = api.parse_weather(dict(current=current, daily=daily))
        self.assertEqual(forecast.temperature, -2)
        self.assertEqual(forecast.icon, "01n")
        self.assertEqual(forecast.daily[1], api.DailyForecast(-3, 4, 0.25, "03d"))
        current["temp"] = float("nan")
        with self.assertRaises(errors.WeatherError):
            api.parse_weather(dict(current=current, daily=daily))

    def test_missing_spi(self):
        """A missing Pi device should produce an actionable console message."""
        driver = MagicMock()
        driver.epd7in5_V2.EPD.return_value.init_fast.side_effect = FileNotFoundError()
        with patch.dict("sys.modules", {"lib.waveshare_epd": driver}):
            with self.assertRaisesRegex(errors.DisplayError, "spidev0"):
                display.write_panel(display.blank_canvas())

    def test_setup_display_failure(self):
        """Remove the hotspot without attempting another write to a broken panel."""
        mask = os.umask(0o077)
        self.addCleanup(os.umask, mask)
        with (patch.object(os, "geteuid", return_value=0),
              patch.object(setup.shutil, "which", return_value="iw"),
              patch.object(setup, "Portal"), patch.object(setup, "display") as clear,
              patch.object(setup, "nm"), patch.object(setup, "profile", return_value=("ap",)),
              patch.object(setup, "remove_profile") as remove,
              patch.object(setup, "serve_setup", side_effect=errors.DisplayError("test"))):
            with self.assertRaises(errors.DisplayError):
                setup.configure(True)
            remove.assert_called_once_with(("ap",))
            clear.assert_not_called()

    def test_network_error(self):
        """Report failed NetworkManager commands without printing their arguments."""
        mask = os.umask(0o077)
        self.addCleanup(os.umask, mask)
        with (patch.object(os, "geteuid", return_value=0),
              patch.object(setup.shutil, "which", return_value="iw"),
              patch.object(setup, "nm", side_effect=subprocess.CalledProcessError(1, "fixture-only"))):
            with self.assertRaisesRegex(errors.NetworkSetupError, "wlan0") as raised:
                setup.configure(True)
            self.assertNotIn("fixture-only", str(raised.exception))
