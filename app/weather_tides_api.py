"""Fetch one weather forecast and local NOAA station observations."""
import datetime as dt
import math
import time
from pprint import pprint

import requests

import api_log
from runtime import read_config

WEATHER = "https://api.openweathermap.org/data/3.0/onecall"
NOAA = "https://api.tidesandcurrents.noaa.gov/api/prod/datagetter"


class DataError(Exception):
    """A safe error message with optional redacted details for the panel."""

    def __init__(self, message, details=None):
        """Keep diagnostics separate from the short console message."""
        super().__init__(message)
        self.details = details


def fetch(url, params, headers=None, parse=None):
    """Retry transient failures with bounded connection and read waits."""
    for attempt in range(1, 4):
        started = time.monotonic()
        response = None
        try:
            response = requests.get(url, params=params, headers=headers, timeout=(5, 20))
            if 400 <= response.status_code < 500:
                raise DataError(f"HTTP {response.status_code}")
            response.raise_for_status()
            data = response.json()
            if not isinstance(data, dict) or "error" in data:
                raise DataError("Service rejected request")
        except (requests.RequestException, ValueError) as exc:
            details = api_log.record(url, params, headers, response, attempt, started, exc)
            if attempt == 3:
                raise DataError("Request failed", details) from None
            time.sleep(0.3 * 2 ** (attempt - 1))
            continue
        except DataError as exc:
            exc.details = api_log.record(url, params, headers, response, attempt, started, exc)
            raise

        # Keep HTTP context until the caller has validated the product.
        try:
            result = parse(data) if parse else data
        except (DataError, KeyError, IndexError, ValueError, TypeError, AttributeError) as exc:
            details = api_log.record(url, params, headers, response, attempt, started, exc)
            if isinstance(exc, DataError):
                exc.details = details
                raise
            raise DataError("Invalid response data", details) from None
        api_log.record(url, params, headers, response, attempt, started)
        return result


def parse_weather(data):
    """Check the fields needed to render today's conditions and three forecasts."""
    current = data["current"]
    report = current["weather"][0]
    report["description"].title()
    report["icon"].strip()
    values = [current[key] for key in ("temp", "feels_like", "wind_speed")]
    for i in range(3):
        day = data["daily"][i]
        values.extend((day["temp"]["min"], day["temp"]["max"], day["pop"]))
        if i:
            day["weather"][0]["icon"].strip()
    if not all(math.isfinite(value) for value in values):
        raise DataError("Invalid weather values")
    return data


def onecall():
    """Return current conditions and daily forecasts."""
    config = read_config()
    return fetch(WEATHER, dict(lat=config["latitude"], lon=config["longitude"],
                               units=config["units"], appid=config["openweather_api_key"],
                               exclude="minutely,hourly"), parse=parse_weather)


def noaa(product, parse, time_zone="lst_ldt", **dates):
    """Use station-local clock time and mean lower low water as datum."""
    config = read_config()
    params = dict(product=product, station=config["noaa_station_id"], datum="MLLW",
                  time_zone=time_zone, format="json", application="APTideTracker",
                  units="english" if config["units"] == "imperial" else "metric", **dates)
    agent = config.get("noaa_user_agent") or "APTideTracker"
    return fetch(NOAA, params, {"User-Agent": agent}, parse=parse)


def chart_levels(start, end, predicted=False):
    """Fetch six-minute samples in UTC so clock changes do not distort the axis."""
    product = "predictions" if predicted else "water_level"
    options = {"interval": "6"} if predicted else {}

    def parse(data):
        """Reject missing or insufficient samples while the response is available."""
        points = []
        for row in data["predictions" if predicted else "data"]:
            if row.get("v") in (None, ""):
                continue
            value = float(row["v"])
            when = dt.datetime.strptime(row["t"], "%Y-%m-%d %H:%M").replace(tzinfo=dt.timezone.utc)
            if math.isfinite(value) and start <= when <= end:
                points.append((when, value))
        if len(points) < 2 or points[-1][0] <= points[0][0]:
            raise DataError(f"Insufficient {product} samples")
        return points

    return noaa(product, parse, time_zone="gmt", begin_date=start.strftime("%Y%m%d %H:%M"),
                end_date=end.strftime("%Y%m%d %H:%M"), **options)


def water_level_24h():
    """Return the past day of observations for the standalone API diagnostic."""
    now = dt.datetime.now(dt.timezone.utc)
    return chart_levels(now - dt.timedelta(days=1), now)


def tides():
    """Return only today's high and low tides."""
    today = dt.date.today()
    date = today.strftime("%Y%m%d")

    def parse(data):
        """Validate high and low predictions for the requested date."""
        events = []
        for row in data["predictions"]:
            when = dt.datetime.strptime(row["t"], "%Y-%m-%d %H:%M")
            if when.date() == today and row["type"] in ("H", "L"):
                events.append((when, row["type"]))
        if not events:
            raise DataError("No tide predictions")
        return events

    return noaa("predictions", parse, begin_date=date, end_date=date, interval="hilo")


def main():
    """Print live data without exposing request parameters."""
    forecast = onecall()
    pprint(forecast["current"])
    pprint(forecast["daily"][:2])
    pprint(water_level_24h())
    pprint(tides())


if __name__ == "__main__":
    try:
        main()
    except (DataError, KeyError, ValueError, TypeError, IndexError):
        raise SystemExit("Unable to retrieve weather or tides.") from None
