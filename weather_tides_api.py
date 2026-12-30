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


def noaa(product, **dates):
    """Use station-local clock time and mean lower low water as datum."""
    config = read_config()
    params = dict(product=product, station=config["noaa_station_id"], datum="MLLW",
                  time_zone="lst_ldt", format="json", application="APTideTracker",
                  units="english" if config["units"] == "imperial" else "metric", **dates)
    agent = config.get("noaa_user_agent") or "APTideTracker"
    return fetch(NOAA, params, {"User-Agent": agent})


def water_level_24h():
    """Return chronological timestamp and measured height pairs."""
    now = dt.datetime.now()
    data = noaa("water_level", begin_date=(now - dt.timedelta(days=1)).strftime("%Y%m%d %H:%M"),
                end_date=now.strftime("%Y%m%d %H:%M"))
    points = []
    for row in data["data"]:
        if row.get("v") in (None, ""):
            continue
        value = float(row["v"])
        if math.isfinite(value):
            points.append((dt.datetime.strptime(row["t"], "%Y-%m-%d %H:%M"), value))
    if len(points) < 2 or points[-1][0] <= points[0][0]:
        raise DataError("Insufficient observations")
    return points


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
