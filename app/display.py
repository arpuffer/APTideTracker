"""Shared drawing helpers and Waveshare panel lifecycle."""
from contextlib import suppress
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

from .errors import DisplayError

PANEL_SIZE = (800, 480)


def blank_canvas() -> Image.Image:
    """Create a white one-bit image matching the panel."""
    return Image.new("1", PANEL_SIZE, 255)


@lru_cache(maxsize=20)
def font(size: int) -> ImageFont.FreeTypeFont:
    """Use scalable fonts even on older Raspberry Pi OS Pillow releases."""
    return ImageFont.truetype("DejaVuSans.ttf", size)


def label(draw: ImageDraw.ImageDraw, x: int, y: int, text: str,
          size: int = 16, width: int = 190) -> None:
    """Center text within a column and clip unusually long labels."""
    while size > 12 and draw.textlength(text, font=font(size)) > width:
        size -= 1
    if draw.textlength(text, font=font(size)) > width:
        while text and draw.textlength(text + "…", font=font(size)) > width:
            text = text[:-1]
        text += "…"
    draw.text((x, y), text, font=font(size), fill=0, anchor="mt")


def write_panel(image: Image.Image, fast: bool = True) -> None:
    """Power down after each write, including failed transfers."""
    try:
        _transfer(image, fast)
    except FileNotFoundError as exc:
        raise DisplayError("Cannot open the panel. Check SPI and /dev/spidev0.0.") from exc
    except TimeoutError as exc:
        raise DisplayError("Display timed out. Check the panel connection.") from exc
    except (ImportError, OSError, RuntimeError) as exc:
        raise DisplayError(f"Display update failed ({type(exc).__name__}).") from exc


def _transfer(image: Image.Image, fast: bool) -> None:
    """Run one driver transaction and preserve the original transfer error."""
    # Importing the driver initializes GPIO. Keep it out of dry runs and setup CLI help.
    from lib.waveshare_epd import epd7in5_V2

    epd = epd7in5_V2.EPD()
    if (epd.init_fast() if fast else epd.init()) != 0:
        raise DisplayError("Display initialization failed")
    try:
        epd.display(epd.getbuffer(image))
    except TimeoutError:
        # ReadBusy already powered down the panel after exhausting its polls.
        raise
    except BaseException:
        with suppress(Exception):
            epd.sleep()
        raise
    else:
        epd.sleep()
