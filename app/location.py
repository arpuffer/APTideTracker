"""Resolve optional location settings during the first connected refresh."""
import math

from . import runtime
from . import weather_tides_api as api
from .errors import TideError, WeatherError


def place_name(config: runtime.Config) -> str:
    """Use the nearest locality returned by OpenWeather."""
    def parse(data):
        """Reject empty offshore results and malformed display labels."""
        places = data["places"]
        if not places:
            raise WeatherError("No nearby place found. Set location_name in config.json.")
        name = places[0]["name"].strip()
        if not name or not name.isprintable() or len(name) > 512:
            raise ValueError
        return name

    return api.fetch(api.GEOCODE, dict(lat=config["latitude"], lon=config["longitude"],
                                       limit=1, appid=config["openweather_api_key"]), parse=parse)


def nearest_station(config: runtime.Config) -> str:
    """Rank active NOAA gauges that also have reference tide predictions."""
    headers = {"User-Agent": config["noaa_user_agent"]}
    lat, lon = math.radians(float(config["latitude"])), math.radians(float(config["longitude"]))

    def active(data):
        """Only active gauges can supply the observed part of the chart."""
        ids = {row["id"] for row in data["stations"] if isinstance(row.get("id"), str)}
        if not ids:
            raise TideError("No active NOAA gauges returned")
        return ids

    gauges = api.fetch(api.STATIONS, {"type": "waterlevels"}, headers, parse=active)

    def closest(data):
        """Compare haversines of great-circle distances, including across 180°."""
        candidates = []
        for row in data["stations"]:
            if row.get("type") != "R" or not row.get("id") or row["id"] not in gauges:
                continue
            try:
                y, x = float(row["lat"]), float(row["lng"])
            except (KeyError, TypeError, ValueError):
                continue
            if not (-90 <= y <= 90 and -180 <= x <= 180):
                continue
            y, x = math.radians(y), math.radians(x)
            distance = (math.sin((y - lat) / 2) ** 2 +
                        math.cos(lat) * math.cos(y) * math.sin((x - lon) / 2) ** 2)
            candidates.append((distance, row["id"]))
        if not candidates:
            raise TideError("No matching NOAA gauge. Set noaa_station_id in config.json.")
        return min(candidates)[1]

    return api.fetch(api.STATIONS, {"type": "tidepredictions"}, headers, parse=closest)


def resolve(config: runtime.Config, only: str | None = None) -> runtime.Config:
    """Cache automatic results and keep independent manual overrides across moves."""
    cache = config.get("location_lookup")
    if not isinstance(cache, dict):
        cache = {}
    coords = [float(config["latitude"]), float(config["longitude"])]
    updated = config.copy()
    automatic = {"coordinates": coords}
    for field, lookup in (("location_name", place_name), ("noaa_station_id", nearest_station)):
        value = config.get(field, "").strip()
        if value and value != cache.get(field):
            continue
        if only and only != field:
            if value and cache.get("coordinates") == coords:
                automatic[field] = value
            elif value:
                updated[field] = ""
            continue
        if not value or cache.get("coordinates") != coords:
            updated[field] = lookup(config)
        automatic[field] = updated[field]
    if len(automatic) > 1:
        updated["location_lookup"] = automatic
    elif cache:
        updated.pop("location_lookup")
    if updated != config:
        runtime.save_config(updated)
    return updated
