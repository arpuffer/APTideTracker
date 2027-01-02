# Repository layout

| Checkout | Purpose |
| --- | --- |
| `app/` | Launcher, recovery, dashboard, Wi-Fi setup, API and logging code |
| `assets/icons/` | Weather icons |
| `lib/waveshare_epd/` | Bundled Waveshare driver and native libraries |
| `scripts/` | Pi command wrapper, systemd units, `installation_helpers.py`, optional watchdog and USB console |
| `tests/` | Offline unittest suite |
| `config.example.json` | Development template with no credentials |
| `install.sh`, `uninstall.sh` | Installation and purge entry points |

## Running from a checkout

Run commands from the repository root using the package name. This keeps
the same imports for development, tests and deployed code.

```sh
python3 -m app.run_once --help
python3 -m app.setup_wifi --help
python3 -B -m unittest
```

The checkout reads `config.json` at the repository root and uses
`assets/icons/`. The shared runtime module owns configuration reads, atomic
writes and the process lock. The display module provides a one-bit canvas,
font helpers and panel writes. The driver loads only on a physical write.

## Installed commands

The installer puts the Python package in `/opt/aptidetracker/app/`. The
`aptidetracker` command runs `python3 -m app.run_once` from its parent directory.
For standalone setup with both QR screens, run `cd /opt/aptidetracker && sudo python3 -m app.setup_wifi --display`.

Icons remain in `/opt/aptidetracker/images/icon/`, drivers in
`/opt/aptidetracker/lib/`, configuration in `/etc/aptidetracker/config.json`
with private recovery files beside it and logs in `/var/log/aptidetracker/`.
