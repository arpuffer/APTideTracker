"""Manually onboard if needed and perform exactly one refresh."""
import argparse
import os

import setup_wifi
from runtime import exclusive, read_config


def needs_setup(data):
    """Recognize incomplete settings without checking connectivity."""
    try:
        setup_wifi.settings(data, data)
    except (AttributeError, TypeError, ValueError):
        return True
    return False


def run(force_setup=False, console=False):
    """Keep ownership through the handoff from setup to the tracker."""
    with exclusive():
        data = read_config()
        if force_setup or needs_setup(data):
            setup_wifi.configure(not console)
        import tide_tracker
        return tide_tracker.main()


def main():
    """Parse manual invocation options."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--setup", action="store_true", help="Force Wi-Fi setup")
    parser.add_argument("--console", action="store_true", help="Skip setup QR screens only")
    args = parser.parse_args()
    if os.geteuid():
        parser.error("Run with sudo on the Pi")
    return run(args.setup, args.console)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130)
