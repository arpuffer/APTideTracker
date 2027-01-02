"""Fetch one weather forecast and local NOAA station observations."""
from collections.abc import Callable
from dataclasses import dataclass
import datetime as dt
from email.utils import parsedate_to_datetime
import math
import time
from pprint import pprint
from typing import Any, NamedTuple, TypeVar, overload

import requests

from . import api_log
from .errors import DataError, TideError, TrackerError, WeatherError
from .runtime import ICON_DIR, read_config

GEOCODE = "https://api.openweathermap.org/geo/1.0/reverse"
STATIONS = "https://api.tidesandcurrents.noaa.gov/mdapi/prod/webapi/stations.json"
WEATHER = "https://api.openweathermap.org/data/3.0/onecall"
NOAA = "https://api.tidesandcurrents.noaa.gov/api/prod/datagetter"


Payload = dict[str, Any]
Result = TypeVar("Result")
MAX_ATTEMPTS = 3
REQUEST_TIMEOUT = (5, 20)  # Connect and read timeouts in seconds.


@dataclass(frozen=True)
class DailyForecast:
    """Daily temperatures in the requested units and precipitation probability."""

    low: float
    high: float
    precipitation: float
    icon: str
    sunrise: dt.datetime | None = None
    sunset: dt.datetime | None = None


@dataclass(frozen=True)
class WeatherForecast:
    """Current conditions and the three days shown on the dashboard."""

    temperature: float
    feels_like: float
    wind_speed: float
    description: str
    icon: str
    daily: tuple[DailyForecast, ...]


class WaterLevel(NamedTuple):
    """An observation or prediction at a UTC timestamp, relative to MLLW."""

    when: dt.datetime
    height: float


class TideEvent(NamedTuple):
    """A high or low tide in station-local time."""

    when: dt.datetime
    kind: str


@overload
def fetch(url: str, params: Payload, headers: dict[str, str] | None = None,
          *, parse: Callable[[Payload], Result]) -> Result: ...


@overload
def fetch(url: str, params: Payload, headers: dict[str, str] | None = None,
          *, parse: None = None) -> Payload: ...


def fetch(url: str, params: Payload, headers: dict[str, str] | None = None,
          *, parse: Callable[[Payload], Result] | None = None) -> Payload | Result:
    """Retry transient failures with bounded connection and read waits."""
    failure = TideError if url in (NOAA, STATIONS) else WeatherError
    details = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        started = time.monotonic()
        response = None
        try:
            response = requests.get(url, params=params, headers=headers, timeout=REQUEST_TIMEOUT)
            if 400 <= response.status_code < 500:
                raise failure(f"HTTP {response.status_code}")
            response.raise_for_status()
            data = response.json()
            if url == GEOCODE and isinstance(data, list):
                data = {"places": data}
            if not isinstance(data, dict) or "error" in data:
                raise failure("Service rejected request")
        except (requests.RequestException, ValueError) as exc:
            details = api_log.record(url, params, headers, response, attempt, started, exc)
            if attempt == MAX_ATTEMPTS:
                break
            time.sleep(0.3 * 2 ** (attempt - 1))
            continue
        except DataError as exc:
            if response is not None:
                exc.status = response.status_code
                if exc.status == 429:
                    delay = response.headers.get("Retry-After", "")
                    try:
                        exc.retry_at = (time.time() + int(delay) if delay.isdigit()
                                        else parsedate_to_datetime(delay).timestamp())
                    except (ValueError, OverflowError, TypeError, OSError):
                        pass
            exc.details = api_log.record(url, params, headers, response, attempt, started, exc)
            raise

        # Keep HTTP context until the caller has validated the product.
        try:
            result = parse(data) if parse else data
        except (DataError, KeyError, IndexError, ValueError, TypeError, AttributeError, OverflowError) as exc:
            details = api_log.record(url, params, headers, response, attempt, started, exc)
            if isinstance(exc, DataError):
                exc.details = details
                raise
            raise failure("Invalid response data", details) from None
        api_log.record(url, params, headers, response, attempt, started)
        return result
    error = failure("Request failed", details)
    error.transport = response is None
    raise error from None


def solar_time(value: Any) -> dt.datetime | None:
    """Keep optional solar events in UTC until display, tolerating missing polar events."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return None
    try:
        return dt.datetime.fromtimestamp(value, dt.timezone.utc)
    except (ValueError, OverflowError, OSError):
        return None


def parse_weather(data: Payload) -> WeatherForecast:
    """Convert the provider's nested JSON into the fields used by the dashboard."""
    current = data["current"]
    report = current["weather"][0]
    daily = []
    for i in range(3):
        day = data["daily"][i]
        # Today's column uses the current icon instead of the daily outlook.
        icon = day["weather"][0]["icon"] if i else report["icon"]
        sunrise = solar_time(day.get("sunrise"))
        sunset = solar_time(day.get("sunset"))
        if i == 0:
            sunrise = solar_time(current.get("sunrise")) or sunrise
            sunset = solar_time(current.get("sunset")) or sunset
        daily.append(DailyForecast(day["temp"]["min"], day["temp"]["max"], day["pop"],
                                   icon, sunrise, sunset))
    forecast = WeatherForecast(
        temperature=current["temp"],
        feels_like=current["feels_like"],
        wind_speed=current["wind_speed"],
        description=report["description"],
        icon=report["icon"],
        daily=tuple(daily),
    )
    values = [forecast.temperature, forecast.feels_like, forecast.wind_speed]
    for item in daily:
        values.extend((item.low, item.high, item.precipitation))
    if not all(math.isfinite(value) for value in values):
        raise WeatherError("Invalid weather values")
    if not isinstance(forecast.description, str) or any(
            not isinstance(d.icon, str) or len(d.icon) != 3 or not d.icon[:2].isdigit()
            or not (ICON_DIR / (d.icon + ".png")).is_file() for d in daily):
        raise WeatherError("Invalid weather description or icon")
    return forecast


def onecall() -> WeatherForecast:
    """Return current conditions and daily forecasts."""
    config = read_config()
    return fetch(WEATHER, dict(lat=config["latitude"], lon=config["longitude"],
                               units=config["units"], appid=config["openweather_api_key"],
                               exclude="minutely,hourly"), parse=parse_weather)


def noaa(product: str, parse: Callable[[Payload], Result], time_zone: str = "lst_ldt",
         **dates: str) -> Result:
    """Use station-local clock time and mean lower low water as datum."""
    config = read_config()
    params = dict(product=product, station=config["noaa_station_id"], datum="MLLW",
                  time_zone=time_zone, format="json", application="APTideTracker",
                  units="english" if config["units"] == "imperial" else "metric", **dates)
    agent = config.get("noaa_user_agent") or "APTideTracker"
    return fetch(NOAA, params, {"User-Agent": agent}, parse=parse)


def chart_levels(start: dt.datetime, end: dt.datetime, predicted: bool = False) -> list[WaterLevel]:
    """Fetch six-minute samples in UTC so clock changes do not distort the axis."""
    product = "predictions" if predicted else "water_level"
    options = {"interval": "6"} if predicted else {}

    def parse(data: Payload) -> list[WaterLevel]:
        """Reject missing or insufficient samples while the response is available."""
        points = []
        for row in data["predictions" if predicted else "data"]:
            if row.get("v") in (None, ""):
                continue
            value = float(row["v"])
            when = dt.datetime.strptime(row["t"], "%Y-%m-%d %H:%M").replace(tzinfo=dt.timezone.utc)
            if math.isfinite(value) and start <= when <= end:
                points.append(WaterLevel(when, value))
        if len(points) < 2 or points[-1].when <= points[0].when:
            raise TideError(f"Insufficient {product} samples")
        return points

    return noaa(product, parse, time_zone="gmt", begin_date=start.strftime("%Y%m%d %H:%M"),
                end_date=end.strftime("%Y%m%d %H:%M"), **options)


def water_level_24h() -> list[WaterLevel]:
    """Return the past day of observations for the standalone API diagnostic."""
    now = dt.datetime.now(dt.timezone.utc)
    return chart_levels(now - dt.timedelta(days=1), now)


def tides() -> list[TideEvent]:
    """Return only today's high and low tides."""
    today = dt.date.today()
    date = today.strftime("%Y%m%d")

    def parse(data: Payload) -> list[TideEvent]:
        """Validate high and low predictions for the requested date."""
        events = []
        for row in data["predictions"]:
            when = dt.datetime.strptime(row["t"], "%Y-%m-%d %H:%M")
            if when.date() == today and row["type"] in ("H", "L"):
                events.append(TideEvent(when, row["type"]))
        if not events:
            raise TideError("No tide predictions")
        return events

    return noaa("predictions", parse, begin_date=date, end_date=date, interval="hilo")


def main() -> None:
    """Print live data without exposing request parameters."""
    pprint(onecall())
    pprint(water_level_24h())
    pprint(tides())


if __name__ == "__main__":
    try:
        main()
    except (TrackerError, KeyError, ValueError, TypeError, IndexError):
        raise SystemExit("Unable to retrieve weather or tides.") from None
