# Tide Tracker Pi handoff

## Where development stands

The device shows local weather, forecasts, a tide graph and high/low tide times
on e-paper. The immediate task is to test onboarding on a real Pi Zero 2 W.

The original Windows handoff was based on eb8ed74. The WSL branch
`develop-gpt` started from 6b488b1. Scheduled refresh and recovery are opt-in.
See [README.md](README.md) for installation and invocation.

## Current code

The [checkout layout](docs/layout.md) separates application modules, scripts,
tests and assets. Application modules install in `/opt/aptidetracker/app/`.
Upgrades remove the six old top-level application modules. In a checkout,
run modules from the repository root with `python3 -m app.run_once` or
`python3 -m app.setup_wifi`. Local settings
belong in the checkout root. Use `config.example.json` as the blank template.
Confirm `git check-ignore config.json` succeeds before adding real credentials.

- `install.sh` installs OS packages, code under `/opt/aptidetracker` and the
  `aptidetracker` launcher under `/usr/local/bin`. It never starts the tracker.
  Install and purge share the runtime lock. The installer validates the payload
  and existing config before updating, skips APT when dependencies are present,
  and records additions even on partial APT failure. File replacement errors
  trigger rollback of application files. APT and SPI changes persist.
  If `/dev/spidev0.0` is missing, a live install runs `raspi-config nonint do_spi 0`
  and advises a reboot if needed. Staged installs skip SPI. Purge leaves SPI enabled.
  Verify activation and persistence across a reboot on the Pi.
- `uninstall.sh --purge` runs `installation_helpers.py` under the installation lock.
  It removes generated NetworkManager profiles by filename, UUID and ID, the
  launcher, app and private settings. APT additions are recorded across installs.
  Purge checks the simulated plan for collateral changes and keeps APT confirmation.
  Older installs have no package record. Use `--keep-packages` to skip APT.
- `runtime.py` selects `/etc/aptidetracker/config.json` when installed and
  root-level `config.json` in a checkout. It owns atomic saves and resolves the
  icon and diagnostic log directories. A directory
  lock excludes concurrent setup and refresh processes sharing that directory.
  Do not run an old checkout alongside the installation.
- `run_once.py` opens setup on missing or incomplete settings or with
  `--setup`. Invalid JSON stops the run without overwriting it. After setup,
  the launcher runs the tracker once. `--console` suppresses setup QR screens.
- `setup_wifi.py` remains usable independently with optional `--display`.
  It does not start the tracker when invoked directly.
- `api_log.py` records each failed attempt and response validation error in
  `/var/log/aptidetracker/api-errors.log` for installed runs. Debug logging
  of successes requires `APTIDETRACKER_API_DEBUG=1`. Logs have redacted
  credential fields, a 64 KiB body cap and five 5 MiB backups. Purge removes
  installed logs. Offline fixtures cover redaction, retries, rollover and
  write failures. The dashboard shows a brief warning per source. Confirm
  readability and live provider errors on the Pi when available.
- `weather_tides_api.py` uses Requests directly for OpenWeather and NOAA CO-OPS.
  The dashboard receives immutable WeatherForecast and DailyForecast records
  plus WaterLevel and TideEvent named tuples. The standalone API diagnostic
  prints the parsed records. Set the Pi time zone to match the station. A populated config cannot prove
  NetworkManager has a working profile. Use `--setup` to replace credentials.
- `errors.py` groups expected failures under TrackerError. WeatherError and
  TideError retain the final redacted diagnostics. Configuration, setup and
  display errors produce concise console messages. Setup skips the final
  screen clear if a panel transfer failed, but still removes the hotspot.
- `display.py` owns the shared canvas, font and label helpers, refresh modes
  and panel sleep. It imports the Waveshare driver only on physical writes.
- `tide_tracker.py` uses Pillow, DejaVu Sans and assets/icons for the 800 × 480
  screen. Forecast temperatures and tide times use ▲ for highs and ▼ for lows.
  The chart spans six hours of observations and 18 hours of six-minute
  NOAA predictions. A dashed line marks the refresh time at 25% of the plot.
  The badge shows only HH:MM. The existing OpenWeather response supplies
  sunrise and sunset below the tide table. Missing times display as `--:--`.
  Dotted shading marks nighttime below each curve, leaving gaps between
  series blank. Tomorrow's forecast supplies the next sunrise after midnight.
  When the six-hour history reaches yesterday evening, use today's local
  sunset as an estimate because One Call omits yesterday's events.
  Both series use the same MLLW scale. Chart requests use UTC and labels use
  Pi local time. Offline checks cover request windows and marker position.
  Verify legibility and the six-minute prediction request on the Pi.
  Manual refresh exits nonzero on partial or complete data failure.
- The bundled Waveshare driver bounds busy-pin polls and powers down on exhaustion.

## Optional USB console

Run `sudo ./scripts/usb_console.sh -enable` or `-disable` from the checkout on
the Pi Zero 2 W, then reboot. This enables or disables serial-getty@ttyGS0,
manages its own modules-load.d file and adds a marked dwc2 overlay only if
needed. The script is independent of installation and purge.

The user confirmed the direct Windows serial connection with PuTTY works.
Use the PuTTY instructions in README.md for Wi-Fi troubleshooting. Local
script checks used simulated boot files and systemctl. Verify continued
console access through Wi-Fi setup and disabling the console after reboot
on the Pi.

## Optional Wi-Fi recovery

Run `scripts/install_mitigations.py` separately as described in README.md. It schedules
only the two-hour ping and reconnect check, by default as root. It skips
the setup profile and rechecks before changing wlan0. The watchdog has no
application failure history. Updated purge and standalone removal recognize
the managed script and cron entry. Existing custom files are preserved.
Offline tests cover simulated shell commands, duplicate schedules and removal.
Verify cron execution, noninteractive NetworkManager permissions, hotspot
protection and actual reconnection on the Pi using a local console.

## Setup flow implemented in the script

On the Pi Zero 2 W running Trixie, both macOS and Android connected to the
standalone TideTest hotspot after disabling Protected Management Frames (PMF).
Setup now uses pmf=1 only on the temporary WPA2 hotspot. Home profiles keep
NetworkManager defaults. Verify the first QR and full setup flow on the Pi.

1. Create a password-protected 2.4 GHz access point named `TideTracker-Setup`
   with a fresh password. NetworkManager supplies shared IPv4 networking.
   The HTTP server listens on `wlan0` at `http://10.42.0.1:8080/`.
2. The first screen says “Please connect to Tide Tracker via Wifi” and shows
   the Wi-Fi join QR, SSID and password.
3. Poll `iw dev wlan0 station dump` for clients. The second screen says
   “Connected to [device ID]” and shows a QR for the configuration URL.
   The ID is the client's Wi-Fi MAC address, which may be randomized.
   Keep the current client while it remains connected. Return to the first
   screen when the last client leaves.
4. The phone opens the URL by scanning the second QR or entering it manually.
   The form accepts a home SSID and WPA2 passphrase plus the settings below.
5. After validation, close the web server and try the home network. If activation
   fails, remove the failed profile and restore setup. If it succeeds, enable
   autoconnect, atomically replace the JSON file, remove the temporary hotspot
   and clear the setup display. Successful activation alone does not verify
   internet access, API credentials or tide and weather retrieval.

## Configuration contract

| JSON key | Behavior |
| --- | --- |
| `location_name` | Optional display label. Blank uses OpenWeather reverse geocoding. |
| `latitude`, `longitude` | Decimal degree strings, negative south and west. The form shows examples and both browser and server enforce ±90 and ±180 respectively. |
| `noaa_station_id` | Optional string, including leading zeros. Blank selects the nearest eligible NOAA gauge. |
| `location_lookup` | Internal cache of coordinates and automatically resolved values. |
| `openweather_api_key` | Required on first setup. Leave blank to retain a saved key. |
| `units` | `imperial` or `metric`. |
| `noaa_user_agent` | Editable and saved. Sent as the NOAA HTTP User-Agent. Use printable ASCII. |
| `dry_run` | Optional boolean, defaults to false. Hidden and preserved during setup. |

Phase 8 was implemented ahead of phases 5–7. During refresh, `app/location.py`
intersects active NOAA water-level stations with reference prediction stations
(type R), then uses great-circle distance. The portal accepts coordinates only for location.
Changing them in setup clears both saved results and the cache. Wi-Fi-only
changes preserve them. Manual overrides remain available in config.json.
The tracker resolves and atomically saves each lookup independently under
the shared lock. A failed lookup leaves the other result usable. Offline fixtures
cover selection, overrides, caching and failures. Verify the selected place,
gauge and data products on the Pi with live services in phase 7.

## Remaining cleanup phases

5. Restructure the documentation.
6. Add automated testing through GitHub Actions.
7. Run regression tests on the Raspberry Pi.

## Scheduled recovery

The installer supplies opt-in systemd units. See README for enablement.
The timer checks deadlines every minute starting 90 seconds after boot.
`app/recovery.py` saves validated weather and NOAA snapshots in data_cache.json
and per-source retry times, failure categories and the last successful panel
digest in failure_state.json beside config.json. Healthy requests run every
15 minutes. Failed requests retry after 5 minutes, then 30 minutes after
the first hour. OpenWeather 401/403 retries hourly and 429 honors Retry-After.
Snapshots expire after six hours or at local midnight. The dashboard skips
identical physical transfers and marks cached sections with the snapshot time.

Scheduled runs try to reconnect disconnected wlan0. Setup follows 12 hours of
confirmed failed reconnections, limited connectivity with both providers
unreachable, or OpenWeather access denial. Unknown connectivity and provider
outages alone cannot trigger setup. Manual runs bypass deadlines and do not
initiate failure-based setup. The separate cron watchdog remains optional.

Offline tests exercise retry timing, partial rendering, cache expiry, unchanged
panel suppression, setup thresholds and staged unit install/upgrade/purge.
On the Pi, use an independent console and verify boot timing, clock sync,
NetworkManager connectivity reporting, reconnection, live error handling,
cache labels, panel sleep and return from automatic setup. Confirm the timer
remains enabled after reboot. Disable it before manual hardware checks.

## Verification and next steps

The WSL unittest suite uses temporary JSON, mocked networking and display hardware,
synthetic API responses, in-memory drawing and staged installs. It covers settings
preservation, retry, client selection, error exits, lock contention and panel sleep.
Staged purge tests exercise duplicate and
unloaded profiles, package tracking, collateral removal checks and active locks.
Phase 4 passed 39 offline tests, including simulated write failures, partial
APT installs, SPI checks and staged purge. Upgrading a temporary installation
from 206587d preserved fixture settings, logs and all 18 icons. Live APT,
SPI and NetworkManager removal still need Pi verification.
The Windows handoff reported earlier simulated QR decoding. Current physical QR
scanning, NetworkManager, live APIs and panel behavior remain unverified.

The package refactor passed 34 offline tests and a staged upgrade from
206587d. Fixture settings and all 18 icons were preserved. Synthetic metric
and imperial dashboard renders matched the original pixel for pixel. QR state
tests used a mock generator. Verify scannability, Wi-Fi handoff and physical
refresh after reinstalling on the Pi.

### Raspberry Pi checklist

Use a local console or independent connection. Stop any scheduled display writes
during testing. Back up the Pi's configuration privately before submitting changes.
Verify NetworkManager manages `wlan0` and the bundled driver can
access the panel. The following assumes Raspberry Pi OS with NetworkManager and
internet access for installation.

```sh
# Run on the Pi from the repository root.
systemctl is-active NetworkManager
nmcli device status
sudo ./install.sh
# If prompted, reboot and reconnect before continuing.
ls -l /dev/spidev0.0
sudo aptidetracker
```

1. Scan the first QR from a phone. Stay connected even if the phone warns
   that internet is unavailable. Confirm the second screen appears before
   opening the page.
2. Disconnect and reconnect. Check both transitions and scan the second QR.
3. Submit an invalid latitude. Confirm the form rejects it without dropping Wi-Fi.
4. Try a wrong home password. Verify the hotspot returns and the previous JSON
   remains intact. Rejoin the hotspot and reload the page.
5. Submit valid settings for a 2.4 GHz network. Check the saved configuration
   without printing secrets. Reboot and verify automatic Wi-Fi reconnection.
6. Run `sudo aptidetracker` again and verify live weather, tide data
   and the physical display. Check whether repeated setup leaves duplicate
   home profiles in NetworkManager.

For troubleshooting, run `sudo journalctl -fu NetworkManager` in a second console.
To isolate networking from display problems, run `cd /opt/aptidetracker && sudo python3 -m app.setup_wifi` and use the credentials printed on the Pi console.
