"""Shared installation paths, configuration and panel ownership."""
import fcntl
import json
import os
import sys
from contextlib import contextmanager
from pathlib import Path

MODULE_DIR = Path(__file__).resolve().parent
ROOT = MODULE_DIR.parent if MODULE_DIR.name == "app" else MODULE_DIR
ICONS = ROOT / "assets/icons" if MODULE_DIR.name == "app" else ROOT / "images/icon"
INSTALLED = ROOT == Path("/opt/aptidetracker")
CONFIG = (Path("/etc/aptidetracker") if INSTALLED else ROOT) / "config.json"


def read_config():
    """Treat a missing file as first use, but never replace malformed JSON."""
    if CONFIG.is_symlink():
        raise ValueError("Use a regular config.json file")
    if not CONFIG.exists():
        return {}
    data = json.loads(CONFIG.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("dry_run", False), bool):
        raise ValueError("Expected a JSON object with optional boolean dry_run")
    return data


@contextmanager
def exclusive():
    """Lock the directory since setup atomically replaces the JSON inode."""
    fd = os.open(CONFIG.parent, os.O_DIRECTORY | os.O_RDONLY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("Tide Tracker is already running.") from None
        yield
    finally:
        os.close(fd)


def write_panel(image, fast=True):
    """Power down after each write, including failed transfers."""
    if str(ROOT / "lib") not in sys.path:
        sys.path.insert(0, str(ROOT / "lib"))
    from waveshare_epd import epd7in5_V2
    epd = epd7in5_V2.EPD()
    if (epd.init_fast() if fast else epd.init()) != 0:
        raise RuntimeError("Display initialization failed")
    try:
        epd.display(epd.getbuffer(image))
    except TimeoutError:
        # ReadBusy already powered down the panel after exhausting its polls.
        raise
    except BaseException:
        epd.sleep()
        raise
    else:
        epd.sleep()
