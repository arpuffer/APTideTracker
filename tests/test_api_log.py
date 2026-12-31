"""Offline checks for private API diagnostics."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import requests

from app import tide_tracker as tracker
from app import api_log
from app import weather_tides_api as api


class DiagnosticsTests(unittest.TestCase):
    """Exercise requests' real response parsing without contacting the services."""

    def setUp(self):
        """Use disposable logs and disable retry sleeps."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.logs = Path(folder.name) / "logs"
        self.path = self.logs / "api-errors.log"
        self.params = {"appid": "fixture+key/123", "units": "metric"}
        self.get = self.enterContext(patch.object(requests, "get"))
        self.enterContext(patch.object(api.time, "sleep"))
        self.enterContext(patch.object(api_log.runtime, "LOG_DIR", self.logs))
        self.enterContext(patch.dict(os.environ, APTIDETRACKER_API_DEBUG="0"))

    def response(self, status, body):
        """Build an HTTP response including cookies and an authorization header."""
        response = requests.Response()
        response.status_code = status
        response.reason = "Bad Request" if status == 400 else "Test"
        response._content = body.encode()
        response.request = requests.Request("GET", api.WEATHER, params=self.params,
            headers={"Authorization": "Bearer fakeAuth", "Cookie": "sid=fakeSession",
                     "Accept": "application/json"}).prepare()
        response.url = response.request.url
        response.headers.update({"Set-Cookie": "id=fakeCookie; Path=/; HttpOnly", "X-Trace": "test-id"})
        return response

    def entries(self):
        """Read one JSON object per attempt."""
        return [json.loads(line) for line in self.path.read_text().splitlines()]

    def test_error(self):
        """Capture useful request and response fields without credential copies."""
        self.get.return_value = self.response(400, json.dumps({
            "error": "fixture+key/123 fixture%2Bkey%2F123 fakeAuth fakeSession fakeCookie",
            "password": "unknownPassword", "message": "No data found"}))
        with self.assertRaises(api.DataError):
            api.fetch(api.WEATHER, self.params)
        for secret in ("fixture", "fakeAuth", "fakeSession", "fakeCookie", "unknownPassword"):
            self.assertNotIn(secret, self.path.read_text())
        entry, = self.entries()
        self.assertTrue(entry["request"]["url"].startswith(api.WEATHER + "?"))
        self.assertIn("units=metric", entry["request"]["url"])
        self.assertEqual(entry["request"]["headers"]["Accept"], "application/json")
        self.assertEqual(entry["response"]["headers"]["X-Trace"], "test-id")
        self.assertEqual(entry["response"]["reason"], "Bad Request")
        self.assertIn("No data found", entry["response"]["body"])
        self.assertEqual(entry["attempt"], 1)
        self.assertIn("duration_ms", entry)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    def test_retry(self):
        """Keep both failed attempts and omit the eventual success."""
        self.get.side_effect = [requests.Timeout("appid=fixture+key/123"),
                                self.response(503, "busy"), self.response(200, "{}")]
        self.assertEqual(api.fetch(api.WEATHER, self.params), {})
        first, second = self.entries()
        self.assertIsNone(first["response"])
        self.assertEqual(first["error"]["type"], "Timeout")
        self.assertTrue(first["error"]["traceback"])
        self.assertNotIn("fixture", self.path.read_text())
        self.assertEqual(second["attempt"], 2)
        self.assertEqual(second["response"]["status"], 503)

    def test_invalid_data(self):
        """Log errors returned with a successful HTTP status."""
        self.get.return_value = self.response(200, '{"predictions":[]}')
        with patch.object(api, "read_config", return_value={"units":"metric", "noaa_station_id":"001"}):
            with self.assertRaises(api.TideError) as raised:
                api.tides()
        self.assertEqual(raised.exception.details["response"]["status"], 200)
        entry, = self.entries()
        self.assertEqual(entry["service"], "NOAA")
        self.assertEqual(entry["request"]["params"]["interval"], "hilo")
        self.assertEqual(entry["response"]["body"], '{"predictions":[]}')

    def test_rotation(self):
        """Exercise debug opt-in, body limits and private rollover files."""
        self.get.return_value = self.response(200, json.dumps({"test": "x"*100}))
        api.fetch(api.WEATHER, self.params)
        self.assertFalse(self.path.exists())
        with patch.dict(os.environ, APTIDETRACKER_API_DEBUG="1"), \
                patch.object(api_log, "MAX_BYTES", 100), patch.object(api_log, "BODY_LIMIT", 20):
            for _ in range(8):
                api.fetch(api.WEATHER, self.params)
        self.assertEqual(len(list(self.logs.iterdir())), 6)
        for path in self.logs.iterdir():
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            response = json.loads(path.read_text())["response"]
            self.assertTrue(response["truncated"])
            self.assertEqual(len(response["body"]), 20)

    def test_write_failure(self):
        """A broken log directory cannot replace the original API error."""
        self.logs.touch()
        self.get.return_value = self.response(400, "fixture+key/123")
        with patch("sys.stderr") as output, self.assertRaisesRegex(api.WeatherError, "HTTP 400"):
            api.fetch(api.WEATHER, self.params)
        self.assertNotIn("fixture", str(output.write.call_args_list))

    def panel_text(self):
        """Capture and check actual text bounds without opening a preview."""
        with self.assertRaises(api.DataError) as caught:
            api.fetch(api.WEATHER, self.params)
        draw = tracker.ImageDraw.Draw(tracker.Image.new("1", (800, 480)))
        with patch.object(draw, "text", wraps=draw.text) as render:
            tracker.error_screen(draw, "Weather", str(caught.exception), caught.exception.details)
        for call in render.call_args_list:
            x, y, right, bottom = draw.textbbox(*call.args, font=call.kwargs["font"],
                                                 anchor=call.kwargs["anchor"])
            self.assertTrue(0 <= x <= right <= 800 and 0 <= y <= bottom <= 480)
        return " ".join(call.args[1] for call in render.call_args_list)

    def test_display_http_error(self):
        """Fit long responses while preserving the URL, status and provider message."""
        self.get.return_value = self.response(400, "No data found fakeCookie " + "a"*10000)
        text = self.panel_text()
        for field in ("HTTP 400 Bad Request", "No data found", "GET", "units=metric",
                      "X-Trace=test-id", "Trace", "More details", "api-errors.log"):
            self.assertIn(field, text)
        for secret in ("fixture", "fakeAuth", "fakeSession", "fakeCookie"):
            self.assertNotIn(secret, text)

    def test_display_timeout(self):
        """Use the last failed attempt even if the log cannot be written."""
        self.logs.touch()
        self.get.side_effect = requests.Timeout("Failed for appid=fixture+key/123")
        with patch("sys.stderr"):
            text = self.panel_text()
        for field in ("No HTTP response", "Attempt 3", "Timeout", "Could not save"):
            self.assertIn(field, text)
        self.assertNotIn("fixture", text)
