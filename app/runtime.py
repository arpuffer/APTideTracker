"""Application paths, configuration persistence and process locking."""
import fcntl
import json
import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .errors import ConfigurationError

# Preserve unknown keys when saving settings from the portal.
Config = dict[str, Any]

APP_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = APP_DIR.parent
INSTALLED = PROJECT_ROOT == Path("/opt/aptidetracker")
CONFIG_PATH = (Path("/etc/aptidetracker") if INSTALLED else PROJECT_ROOT) / "config.json"
LOG_DIR = Path("/var/log/aptidetracker") if INSTALLED else Path.home() / ".local/state/aptidetracker"
ICON_DIR = PROJECT_ROOT / "assets/icons"
if not ICON_DIR.is_dir():
    # Installed and staged builds retain the original Pi asset layout.
    ICON_DIR = PROJECT_ROOT / "images/icon"


def read_config() -> Config:
    """Treat a missing file as first use, but never replace malformed JSON."""
    if CONFIG_PATH.is_symlink():
        raise ConfigurationError("Use a regular config.json file")
    if not CONFIG_PATH.exists():
        return {}
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ConfigurationError("Invalid JSON in config.json") from exc
    except OSError as exc:
        raise ConfigurationError("Cannot read config.json") from exc
    if not isinstance(data, dict) or not isinstance(data.get("dry_run", False), bool):
        raise ConfigurationError("Expected a JSON object with optional boolean dry_run")
    return data


def save_config(data: Config) -> None:
    """Replace atomically and retain the tracker user's access after sudo."""
    try:
        replace_json(CONFIG_PATH, data)
    except OSError as exc:
        raise ConfigurationError("Cannot save config.json") from exc


def replace_json(destination: Path, data: Config) -> None:
    """Write a private temporary file on the same filesystem as the config."""
    owner = CONFIG_PATH.stat() if CONFIG_PATH.exists() else CONFIG_PATH.parent.stat()
    fd, name = tempfile.mkstemp(dir=destination.parent)
    path = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(data, out, indent=4, ensure_ascii=False)
            out.write("\n")
            out.flush()
            os.fsync(out.fileno())
        os.chown(path, owner.st_uid, owner.st_gid)
        os.replace(path, destination)
    finally:
        path.unlink(missing_ok=True)


@contextmanager
def exclusive() -> Iterator[None]:
    """Lock the directory since setup atomically replaces the JSON inode."""
    fd = os.open(CONFIG_PATH.parent, os.O_DIRECTORY | os.O_RDONLY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("Tide Tracker is already running.") from None
        yield
    finally:
        os.close(fd)
