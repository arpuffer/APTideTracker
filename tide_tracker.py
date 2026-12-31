"""One Tide Tracker refresh for the 800 × 480 Waveshare panel.

Based on the TideTracker display by Sam Baker.
"""
import datetime as dt
import re
import sys
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

import weather_tides_api as api
from runtime import ROOT, exclusive, read_config, write_panel


@lru_cache(maxsize=20)
def font(size):
    """Use scalable fonts even on older Raspberry Pi OS Pillow releases."""
    return ImageFont.truetype("DejaVuSans.ttf", size)


def label(draw, x, y, text, size=16, width=190):
    """Center text within a column and clip unusually long labels."""
    while size > 12 and draw.textlength(text, font=font(size)) > width:
        size -= 1
    if draw.textlength(text, font=font(size)) > width:
        while text and draw.textlength(text + "…", font=font(size)) > width:
            text = text[:-1]
        text += "…"
    draw.text((x, y), text, font=font(size), fill=0, anchor="mt")


def icon(canvas, code, x):
    """Use only bundled OpenWeather icon names."""
    if not re.fullmatch(r"[0-9]{2}[dn]", code):
        raise ValueError("Unknown icon")
    with Image.open(ROOT / "images" / "icon" / (code + ".png")) as image:
        canvas.paste(image.resize((130, 130)), (x - 65, 45))


def weather(canvas, draw, config, forecast, now):
    """Draw current conditions and three days of forecast data."""
    unit, speed = ("°F", "mph") if config["units"] == "imperial" else ("°C", "m/s")
    current = forecast["current"]
    report = current["weather"][0]
    label(draw, 200, 10, config["location_name"], 32, 380)
    icon(canvas, report["icon"], 110)
    label(draw, 110, 178, report["description"].title(), 19, 215)
    label(draw, 305, 50, f"{current['temp']:.0f}{unit}", 32)
    label(draw, 305, 89, f"Feels like {current['feels_like']:.0f}{unit}")
    label(draw, 305, 111, f"Wind {current['wind_speed']:.1f} {speed}")
    label(draw, 200, 214, now.astimezone().strftime("Last updated %m/%d %H:%M"), 16, 380)
    for i, x in enumerate((305, 500, 700)):
        day = forecast["daily"][i]
        temp = day["temp"]
        if i:
            heading = "Tomorrow" if i == 1 else (dt.date.today() + dt.timedelta(days=2)).strftime("%A")
            label(draw, x, 15, heading, 23)
            icon(canvas, day["weather"][0]["icon"], x)
        label(draw, x, 178 if i else 138,
              f"High {temp['max']:.0f}{unit}  Low {temp['min']:.0f}{unit}", 16, 175)
        label(draw, x, 204 if i else 161, f"Precip: {day['pop']:.0%}")
    for x in (400, 600):
        draw.line((x, 10, x, 225), fill=0, width=2)
    draw.line((25, 239, 775, 239), fill=0, width=3)


def graph(draw, start, now, end, observed, predicted, units):
    """Divide the chart at refresh time, independent of NOAA reporting latency."""
    unit = "ft" if units == "imperial" else "m"
    left, right, top, bottom = 220, 760, 296, 440

    def x_at(when):
        """Map elapsed UTC time to pixels, including across midnight."""
        return left + round((right - left) * ((when - start) / (end - start)))

    marker = x_at(now)
    label(draw, (left + marker)//2, 260, "Observed", 18, 125)
    label(draw, (marker + right)//2, 260, f"Predicted tide ({unit}, MLLW)", 18, 390)
    values = [v for _, v in observed + predicted]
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
        path = [(x_at(t), bottom - round((bottom-top) * (v-low)/(high-low)))
                for t, v in series]
        draw.line(path, fill=0, width=3)

    for y in range(top, bottom, 10):
        draw.line((marker, y, marker, y+5), fill=0, width=2)
    draw.polygon([(marker-7, top-10), (marker+7, top-10), (marker, top)], fill=0)
    draw.rounded_rectangle((marker-49, 446, marker+49, 474), radius=5, fill=0)
    draw.text((marker, 460), now.astimezone().strftime("NOW %H:%M"),
              font=font(15), fill=255, anchor="mm")


def main():
    """Render one complete update or a single error screen and return status."""
    config = read_config()
    canvas = Image.new("1", (800, 480), 255)
    draw = ImageDraw.Draw(canvas)
    status = 0
    source = "Weather"
    try:
        now = dt.datetime.now(dt.timezone.utc).replace(second=0, microsecond=0)
        start = now - dt.timedelta(hours=6)
        end = now + dt.timedelta(hours=18)
        weather(canvas, draw, config, api.onecall(), now)
        source = "Water level"
        observed = api.chart_levels(start, now)
        source = "Tide prediction"
        predicted = api.chart_levels(now, end, predicted=True)
        graph(draw, start, now, end, observed, predicted, config["units"])
        label(draw, 80, 255, "Today's tides", 20, 150)
        for i, (when, kind) in enumerate(api.tides()):
            name = "High" if kind == "H" else "Low"
            label(draw, 80, 301 + i * 25, f"{name}  {when:%H:%M}", 17)
    except (api.DataError, KeyError, IndexError, TypeError, ValueError, OSError) as exc:
        status = 1
        reason = str(exc) if isinstance(exc, api.DataError) else type(exc).__name__
        print(f"{source} failed ({reason})", file=sys.stderr)
        draw.rectangle((0, 0, 799, 479), fill=255)
        label(draw, 400, 180, source + " unavailable", 38, 760)
        label(draw, 400, 255, dt.datetime.now().strftime("Update failed %m/%d %H:%M"), 22, 760)
    if config.get("dry_run", False):
        canvas.show()
    else:
        write_panel(canvas, fast=True)
    return status


if __name__ == "__main__":
    with exclusive():
        raise SystemExit(main())
