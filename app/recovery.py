"""Persist independent provider schedules and validated dashboard snapshots."""
from dataclasses import asdict
import datetime as dt
import json
import subprocess
import sys
import time

from . import location, runtime
from . import weather_tides_api as api
from .errors import DataError

STATE = "failure_state.json"
CACHE = "data_cache.json"
NORMAL = 900
SETUP_AFTER = 12 * 3600
SOURCES = ("weather", "tides")


def load(name):
    """Treat missing or unreadable state as a cold start."""
    try:
        path = runtime.CONFIG_PATH.with_name(name)
        data = json.loads(path.read_text()) if not path.is_symlink() else {}
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save(name, data):
    """Keep the display usable even when storage is full."""
    try:
        runtime.replace_json(runtime.CONFIG_PATH.with_name(name), data)
    except OSError:
        print(f"Cannot save {name}", file=sys.stderr)


def network():
    """Reconnect only a disconnected wlan0. Unknown connectivity is inconclusive."""
    def nm(*args):
        """Bound NetworkManager calls and discard connection names."""
        return subprocess.check_output(["nmcli", "-w", "20", *args], timeout=25,
                                       stderr=subprocess.DEVNULL, text=True).strip()

    try:
        if nm("-g", "GENERAL.STATE", "device", "show", "wlan0").split()[0] == "30":
            try:
                nm("device", "connect", "wlan0")
            except subprocess.SubprocessError:
                return "wifi"
        if nm("networking", "connectivity", "check") in ("none", "limited", "portal"):
            return "internet"
    except (OSError, subprocess.SubprocessError, IndexError):
        pass
    return None


def failed(previous, category, now, retry_at=0):
    """Count consecutive failures separately from actionable setup conditions."""
    since = min(now, previous.get("since", now))
    delay = 3600 if category == "credentials" else (300 if now - since < 3600 else 1800)
    result = dict(since=since, last=now, category=category,
                  due=retry_at if retry_at > now else now + delay)
    if category in ("credentials", "wifi", "internet"):
        result["action_since"] = (previous.get("action_since", now)
                                  if previous.get("category") == category else now)
    return result


def needs_setup(state):
    """Only confirmed connectivity and credential problems warrant a hotspot."""
    for key in ("weather", "network"):
        row = state.get(key, {})
        if row.get("category") in ("credentials", "wifi", "internet"):
            if row.get("last", 0) - row.get("action_since", float("inf")) >= SETUP_AFTER:
                return True
    return False


def fetch(source, config, now):
    """Serialize only dashboard fields, never provider payloads or request details."""
    if source == "weather":
        location.resolve(config, "location_name")
        data = asdict(api.onecall())
        for day in data["daily"]:
            for key in ("sunrise", "sunset"):
                if day[key]:
                    day[key] = day[key].isoformat()
        return data
    location.resolve(config, "noaa_station_id")
    anchor = now.replace(second=0, microsecond=0)
    observed = api.chart_levels(anchor - dt.timedelta(hours=6), anchor)
    predicted = api.chart_levels(anchor, anchor + dt.timedelta(hours=18), predicted=True)
    return [[(when.isoformat(), value) for when, value in rows]
            for rows in (observed, predicted, api.tides())]


def restore(source, entry, now):
    """Expire relative day labels at midnight and age out stale observations."""
    try:
        stamp = dt.datetime.fromtimestamp(entry["time"], dt.timezone.utc)
        age = (now - stamp).total_seconds()
        if not 0 <= age < 6 * 3600 or stamp.astimezone().date() != now.astimezone().date():
            return None
        data = entry["data"]
        if source == "weather":
            days = []
            for day in data["daily"]:
                item = day.copy()
                for key in ("sunrise", "sunset"):
                    if item[key]:
                        item[key] = dt.datetime.fromisoformat(item[key])
                days.append(api.DailyForecast(**item))
            if len(days) != 3:
                return None
            return api.WeatherForecast(**dict(data, daily=tuple(days)))
        observed, predicted, events = data
        return tuple([record(dt.datetime.fromisoformat(t), v) for t, v in rows]
                     for rows, record in zip((observed, predicted, events),
                                             (api.WaterLevel, api.WaterLevel, api.TideEvent)))
    except (KeyError, AttributeError, TypeError, ValueError, OverflowError, OSError):
        return None


def update(scheduled):
    """Run due requests independently and retain the last complete result per source."""
    now = time.time()
    state, cache = load(STATE), load(CACHE)
    original = cache.copy()
    config = runtime.read_config()
    identity = [config.get(k) for k in ("latitude", "longitude", "units", "noaa_station_id")]
    if cache.get("identity") != identity:
        state, cache = {}, {}
    for key in (*SOURCES, "network"):
        row = state.get(key)
        if not isinstance(row, dict) or not all(isinstance(row.get(k, 0), (int, float))
                                                for k in ("due", "since", "action_since", "last")):
            state.pop(key, None)
    due = [key for key in SOURCES if not scheduled or state.get(key, {}).get("due", 0) <= now]
    if not due:
        return state, cache

    connection = network() if scheduled else None
    if connection == "wifi":
        state["network"] = failed(state.get("network", {}), connection, now)
        for key in due:
            row = state.setdefault(key, {})
            row["due"] = state["network"]["due"]
            row["missed"] = True
    else:
        # A different source may have detected reconnection before this one's retry.
        due.extend(key for key in SOURCES if key not in due and state.get(key, {}).get("missed"))
        for key in due:
            try:
                data = fetch(key, runtime.read_config(), dt.datetime.fromtimestamp(now, dt.timezone.utc))
                cache[key] = dict(time=now, data=data)
                state[key] = dict(due=now + NORMAL)
            except DataError as exc:
                print(f"{key} failed ({exc})", file=sys.stderr)
                category = "unavailable"
                if exc.transport:
                    category = "unreachable"
                if exc.status == 429:
                    category = "rate limited"
                elif key == "weather" and exc.status in (401, 403):
                    category = "credentials"
                state[key] = failed(state.get(key, {}), category, time.time(), exc.retry_at)
        # Staggered deadlines mean the two transport failures may span timer ticks.
        unreachable = all(state.get(key, {}).get("category") == "unreachable" for key in SOURCES)
        if connection and unreachable:
            state["network"] = failed(state.get("network", {}), connection, now)
        elif scheduled or not unreachable:
            state.pop("network", None)
    identity[-1] = runtime.read_config().get("noaa_station_id")
    cache["identity"] = identity
    if cache != original:
        save(CACHE, cache)
    save(STATE, state)
    return state, cache
