"""One Tide Tracker refresh for the 800 × 480 Waveshare panel.

Based on the TideTracker display by Sam Baker.
"""
import datetime as dt
import hashlib
import re
import sys
import textwrap

from PIL import Image, ImageDraw, ImageFont

from . import display, recovery, runtime
from . import weather_tides_api as api
from .display import font, label
from .errors import TrackerError


HISTORY = dt.timedelta(hours=6)
OUTLOOK = dt.timedelta(hours=18)
ERROR_ROWS = 17


def icon(canvas: Image.Image, code: str, x: int) -> None:
    """Use only bundled OpenWeather icon names."""
    if not re.fullmatch(r"[0-9]{2}[dn]", code):
        raise ValueError("Unknown icon")
    with Image.open(runtime.ICON_DIR / (code + ".png")) as image:
        canvas.paste(image.resize((130, 130)), (x - 65, 45))


def weather(canvas: Image.Image, draw: ImageDraw.ImageDraw, config: runtime.Config,
            forecast: api.WeatherForecast, now: dt.datetime) -> None:
    """Draw current conditions and three days of forecast data."""
    unit, speed = ("°F", "mph") if config["units"] == "imperial" else ("°C", "m/s")
    label(draw, 200, 10, config["location_name"], 32, 380)
    icon(canvas, forecast.icon, 110)
    label(draw, 110, 178, forecast.description.title(), 19, 215)
    label(draw, 305, 50, f"{forecast.temperature:.0f}{unit}", 32)
    label(draw, 305, 89, f"Feels: {forecast.feels_like:.0f}{unit}")
    label(draw, 305, 111, f"Wind {forecast.wind_speed:.1f} {speed}")
    label(draw, 200, 214, now.astimezone().strftime("updated %m/%d %H:%M"), 16, 380)
    for i, x in enumerate((305, 500, 700)):
        day = forecast.daily[i]
        if i:
            heading = "Tomorrow" if i == 1 else (dt.date.today() + dt.timedelta(days=2)).strftime("%A")
            label(draw, x, 15, heading, 23)
            icon(canvas, day.icon, x)
        label(draw, x, 178 if i else 138,
              f"▲ {day.high:.0f}{unit}  ▼ {day.low:.0f}{unit}", 16, 175)
        label(draw, x, 204 if i else 161, f"Precip: {day.precipitation:.0%}")
    for x in (400, 600):
        draw.line((x, 10, x, 225), fill=0, width=2)
    draw.line((25, 239, 775, 239), fill=0, width=3)


def tide_table(draw: ImageDraw.ImageDraw, tides: list[api.TideEvent], today: api.DailyForecast | None) -> None:
    """Keep the solar rows fixed below the variable number of high and low tides."""
    label(draw, 80, 255, "Tides", 20, 150)
    spacing = min(24, 102 // max(1, len(tides)))
    for i, (when, kind) in enumerate(tides):
        symbol = "▲" if kind == "H" else "▼"
        label(draw, 80, 289 + i * spacing, f"{symbol}  {when:%H:%M}", min(17, spacing - 1))
    draw.line((20, 394, 140, 394), fill=0)
    if not today:
        return
    for y, name, event in ((407, "Sunrise", today.sunrise), (433, "Sunset", today.sunset)):
        clock = event.astimezone().strftime("%H:%M") if event else "--:--"
        draw.text((17, y), name, anchor="lt", font=font(17), fill=0)
        draw.text((141, y), clock, anchor="rt", font=font(17), fill=0)


def hatch_night(draw: ImageDraw.ImageDraw, path: list[tuple[int, int]], bottom: int,
                night: set[int]) -> None:
    """Clip staggered dots to each series without filling the observation gap."""
    for (x0, y0), (x1, y1) in zip(path, path[1:]):
        for x in range(x0 + (-x0) % 3, x1, 3):
            if x in night:
                top = y0 + round((y1 - y0) * (x - x0) / (x1 - x0))
                # Offset alternate columns by four pixels to stagger the dots.
                offset = 0 if x % 6 == 0 else 4
                for y in range(top + (offset - top) % 8, bottom, 8):
                    draw.point((x, y), fill=0)


def graph(draw: ImageDraw.ImageDraw, start: dt.datetime, now: dt.datetime, end: dt.datetime,
          observed: list[api.WaterLevel], predicted: list[api.WaterLevel],
          daily: tuple[api.DailyForecast, ...]) -> None:
    """Divide the chart at refresh time, independent of NOAA reporting latency."""
    left, right, top, bottom = 220, 760, 296, 440

    def x_at(when: dt.datetime) -> int:
        """Map elapsed UTC time to pixels, including across midnight."""
        return left + round((right - left) * ((when - start) / (end - start)))

    # Compare absolute times across midnight and daylight saving transitions.
    night = set()
    today = now.astimezone().date()
    for x in range(left, right) if daily else ():
        when = start + (end - start) * ((x - left) / (right - left))
        local = when.astimezone()
        index = (local.date() - today).days
        if index < 0:
            # One Call omits yesterday. Estimate its evening using today's local sunset.
            sunset = daily[0].sunset
            if sunset and local.time() >= sunset.astimezone().time():
                night.add(x)
            continue
        day = daily[index]
        if (day.sunrise and when < day.sunrise) or (day.sunset and when >= day.sunset):
            night.add(x)

    marker = x_at(now)
    label(draw, (left + marker)//2, 253, "Observed", 16, 125)
    label(draw, (marker + right)//2, 253, "Predicted", 16, 390)
    values = [sample.height for sample in observed + predicted]
    low, high = min(values), max(values)
    if high == low:
        high += 1
    for i in range(5):
        fraction = i / 4
        y = bottom - 36 * i
        label(draw, 182, y - 6, f"{low + fraction * (high-low):.2f}", 14, 58)
        when = start + (end - start) * fraction
        if when != now:
            label(draw, x_at(when), 452, when.astimezone().strftime("%H:%M"), 14)
        draw.line((214, y, left, y), fill=0)
    draw.line([(left, top), (left, bottom), (right, bottom)], fill=0)

    # Keep the two series separate. The last measurement can lag the forecast.
    for series in (observed, predicted):
        if len(series) < 2:
            continue
        path = [(x_at(t), bottom - round((bottom-top) * (v-low)/(high-low)))
                for t, v in series]
        hatch_night(draw, path, bottom, night)
        draw.line(path, fill=0, width=3)

    for y in range(top, bottom, 10):
        draw.line((marker, y, marker, y+5), fill=0, width=2)
    draw.polygon([(marker-7, top-10), (marker+7, top-10), (marker, top)], fill=0)
    draw.rounded_rectangle((marker-31, 446, marker+31, 474), radius=5, fill=0)
    draw.text((marker, 460), now.astimezone().strftime("%H:%M"),
              font=font(15), fill=255, anchor="mm")


def error_screen(draw: ImageDraw.ImageDraw, source: str, reason: str,
                 details: dict | None = None) -> None:
    """Show the final failed attempt using only the sanitized diagnostic record."""
    draw.rectangle((0, 0, 799, 479), fill=255)
    title = f"{source} unavailable"
    timestamp = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if not details:
        label(draw, 400, 165, title, 32, 760)
        label(draw, 400, 224, reason, 24, 760)
        label(draw, 400, 280, timestamp, 18, 760)
        return

    timestamp = dt.datetime.fromisoformat(details["timestamp"]).astimezone().strftime("%Y-%m-%d %H:%M:%S")
    request = details["request"]
    response = details["response"]
    error = details["error"]
    status = "No HTTP response"
    if response:
        status = f"HTTP {response['status']} {response['reason']}"
    label(draw, 400, 12, f"{details['service']}  |  {title}", 25, 760)
    label(draw, 400, 48, " ".join(status.split())[:120], 21, 760)
    label(draw, 400, 80, f"{timestamp}     Attempt {details['attempt']}     "
          f"{details['duration_ms']} ms", 16, 760)
    draw.line((16, 106, 784, 106), fill=0, width=2)

    # Budget space per field so a large response cannot hide the failed URL.
    sections = []
    clipped = False

    def add(name: str, value: str) -> None:
        """Wrap long URLs and collapse control characters in remote text."""
        nonlocal clipped
        if not value:
            return
        text = " ".join(str(value).split())
        rows = textwrap.wrap(f"{name} {text}", width=82, break_on_hyphens=False,
                             max_lines=ERROR_ROWS, placeholder="...")
        sections.append(rows)
        clipped |= bool(rows and rows[-1].endswith("..."))

    add(error["type"], error["message"])
    add(request["method"], request["url"])
    if response:
        add("Body", response["body"])
        clipped |= response["truncated"]
    for name, headers in (("Sent", request["headers"]),
                          ("Received", response["headers"] if response else {})):
        add(name, " | ".join(f"{k}={v}" for k, v in headers.items()))
    add("Trace", " <- ".join(reversed(error["traceback"])))

    # Only shorten sections when the entire diagnostic exceeds the panel.
    while sum(map(len, sections)) > ERROR_ROWS:
        longest = max(sections, key=len)
        longest.pop()
        longest[-1] = longest[-1][:79] + "..."
        clipped = True
    lines = [line for section in sections for line in section]
    mono = ImageFont.truetype("DejaVuSansMono.ttf", 15)
    for i, line in enumerate(lines):
        draw.text((18, 116 + 19*i), line, font=mono, fill=0, anchor="lt")
    draw.line((16, 445, 784, 445), fill=0)
    path = details.get("log_path")
    prefix = "More details" if clipped else "Log"
    footer = f"{prefix}  {path}" if path else "Could not save the diagnostic log"
    label(draw, 400, 454, footer, 16, 760)


def dashboard(config, state, cache, now):
    """Keep both halves independent and mark snapshots with their original time."""
    canvas = display.blank_canvas()
    draw = ImageDraw.Draw(canvas)
    forecast = recovery.restore("weather", cache.get("weather"), now)
    tides = recovery.restore("tides", cache.get("tides"), now)
    network = state.get("network", {}).get("category")
    for key, data, y in (("weather", forecast, 0), ("tides", tides, 240)):
        problem = state.get(key, {}).get("category") or network
        credentials = problem == "credentials"
        if credentials:
            problem = "Check OpenWeather key and access"
        elif network and problem in ("wifi", "internet", "unreachable"):
            problem = "Wi-Fi disconnected" if network == "wifi" else "Internet unavailable"
        if not data:
            label(draw, 400, y + 85, f"{key.title()}: {problem or 'unavailable'}", 26, 760)
            hint = ("Run sudo aptidetracker --setup on the Pi" if credentials
                    else "Check Wi-Fi and settings. Run sudo aptidetracker to retry.")
            label(draw, 400, y + 135, hint, 18, 760)
            continue
        stamp = dt.datetime.fromtimestamp(cache[key]["time"], dt.timezone.utc)
        try:
            if key == "weather":
                weather(canvas, draw, config, forecast, stamp)
                if problem:
                    draw.rectangle((0, 208, 398, 237), fill=0)
                    label_text = f"Cached {stamp.astimezone():%H:%M} • {problem}"
                    draw.text((199, 222), label_text, font=font(14), fill=255, anchor="mm")
            else:
                observed, predicted, events = tides
                daily = forecast.daily if forecast else ()
                if problem:
                    predicted = [row for row in predicted if row.when >= now]
                    events = [row for row in events if row.when >= now.astimezone().replace(tzinfo=None)]
                anchor = stamp.replace(second=0, microsecond=0)
                graph(draw, anchor - HISTORY, anchor, anchor + OUTLOOK, observed, predicted, daily)
                tide_table(draw, events, daily[0] if daily else None)
                if problem:
                    draw.rectangle((405, 245, 775, 274), fill=0)
                    draw.text((590, 260), f"Cached {stamp.astimezone():%H:%M} • {problem}",
                              font=font(16), fill=255, anchor="mm")
        except (ValueError, TypeError, IndexError, KeyError, OSError, AttributeError, OverflowError) as exc:
            print(f"{key} drawing failed ({type(exc).__name__})", file=sys.stderr)
            draw.rectangle((0, y, 799, y + 239), fill=255)
            label(draw, 400, y + 100, f"{key.title()} unavailable", 24, 700)
            state.setdefault(key, {})["category"] = "unavailable"
    return canvas


def main(scheduled: bool = False) -> int:
    """Persist schedules before panel access and acknowledge only completed writes."""
    state, cache = recovery.update(scheduled)
    config = runtime.read_config()
    canvas = dashboard(config, state, cache, dt.datetime.now(dt.timezone.utc))
    digest = hashlib.sha256(canvas.tobytes()).hexdigest()
    if config.get("dry_run", False):
        if not scheduled:
            canvas.show()
    elif state.get("panel") != digest:
        display.write_panel(canvas, fast=True)
        state["panel"] = digest
        recovery.save(recovery.STATE, state)
    return int(any(state.get(k, {}).get("category") for k in (*recovery.SOURCES, "network")))


if __name__ == "__main__":
    try:
        with runtime.exclusive():
            raise SystemExit(main())
    except TrackerError as exc:
        raise SystemExit(str(exc)) from None
