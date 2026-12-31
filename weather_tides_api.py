"""Fetch one weather forecast and local NOAA station observations."""
import datetime as dt
import math
import time
from pprint import pprint

import requests

from runtime import read_config

WEATHER = "https://api.openweathermap.org/data/3.0/onecall"
NOAA = "https://api.tidesandcurrents.noaa.gov/api/prod/datagetter"


class DataError(Exception):
    """A safe error message that never contains the request URL or API key."""


def fetch(url, params, headers=None):
    """Retry transient failures with bounded connection and read waits."""
    for attempt in range(3):
        try:
            response = requests.get(url, params=params, headers=headers, timeout=(5, 20))
            if 400 <= response.status_code < 500:
                raise DataError(f"HTTP {response.status_code}")
            response.raise_for_status()
            data = response.json()
            if not isinstance(data, dict) or "error" in data:
                raise DataError("Service rejected request")
            return data
        except (requests.RequestException, ValueError):
            if attempt == 2:
                raise DataError("Request failed") from None
            time.sleep(0.3 * 2 ** attempt)


def onecall():
    """Return current conditions and daily forecasts."""
    config = read_config()
    return fetch(WEATHER, dict(lat=config["latitude"], lon=config["longitude"],
                               units=config["units"], appid=config["openweather_api_key"],
                               exclude="minutely,hourly"))


def noaa(product, time_zone="lst_ldt", **dates):
    """Use station-local clock time and mean lower low water as datum."""
    config = read_config()
    params = dict(product=product, station=config["noaa_station_id"], datum="MLLW",
                  time_zone=time_zone, format="json", application="APTideTracker",
                  units="english" if config["units"] == "imperial" else "metric", **dates)
    agent = config.get("noaa_user_agent") or "APTideTracker"
    return fetch(NOAA, params, {"User-Agent": agent})


def chart_levels(start, end, predicted=False):
    """Fetch six-minute samples in UTC so clock changes do not distort the axis."""
    product = "predictions" if predicted else "water_level"
    options = {"interval": "6"} if predicted else {}
    data = noaa(product, time_zone="gmt", begin_date=start.strftime("%Y%m%d %H:%M"),
                end_date=end.strftime("%Y%m%d %H:%M"), **options)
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


def water_level_24h():
    """Return the past day of observations for the standalone API diagnostic."""
    now = dt.datetime.now(dt.timezone.utc)
    return chart_levels(now - dt.timedelta(days=1), now)


def tides():
    """Return only today's high and low tides."""
    today = dt.date.today()
    date = today.strftime("%Y%m%d")
    data = noaa("predictions", begin_date=date, end_date=date, interval="hilo")
    events = []
    for row in data["predictions"]:
        when = dt.datetime.strptime(row["t"], "%Y-%m-%d %H:%M")
        if when.date() == today and row["type"] in ("H", "L"):
            events.append((when, row["type"]))
    if not events:
        raise DataError("No tide predictions")
    return events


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
