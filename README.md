# Tide Tracker Pi

The tracker shows weather, two upcoming forecasts, a tide chart and today's
high and low tides on a Waveshare 7.5-inch V2 monochrome panel. Sunrise and
sunset appear below the tide times. Staggered dots under the curve mark
nighttime. The black badge shows the last refresh time, with six hours of
observed levels to its left
and 18 hours of predicted tides to its right. Times use the Pi's local clock.

## Optional USB serial console on the Pi Zero 2 W

Use this to keep a terminal open while Wi-Fi setup switches networks. From
the checkout on the Pi, run `sudo ./scripts/usb_console.sh -enable` and then
`sudo reboot`. The USB data port will operate as a serial device. Disconnect
USB keyboards and disable any other USB gadget using that port first.

### Connect from Windows with PuTTY

1. Connect the Pi's **USB** port to the PC with a data cable. The **PWR IN**
   port carries power only.
2. In Windows Device Manager, expand **Ports (COM & LPT)** and find the Pi's
   USB serial port. You can also run `Get-PnpDevice -Class Ports -PresentOnly`
   in PowerShell.
3. In PuTTY select **Serial**, enter the assigned port (for example `COM5`)
   and set the speed to `115200`. Under **Connection → Serial**, use 8 data
   bits, 1 stop bit, no parity and no flow control.
4. Select **Open**, press Enter and log in with your Pi credentials.
   Run `sudo aptidetracker --setup` at the Pi prompt to test onboarding.

To undo, run `sudo ./scripts/usb_console.sh -disable` on the Pi and reboot.
The script operates independently of app installation and purge. Disable
it separately if you want to restore USB host operation.

## Install and run on the Pi

Use a Pi Zero 2 W with Raspberry Pi OS Bookworm or newer, NetworkManager managing
`wlan0` and the Pi time zone set to the NOAA station's local time.
Set the Wi-Fi country with `sudo raspi-config` if needed. Have
internet access for package installation. Stop any old tracker cron job first.

**Use a local console or independent connection. Setup takes over Wi-Fi and can
disconnect SSH.** From the repository root on the Pi, run

```sh
sudo ./install.sh
```

If `/dev/spidev0.0` is missing, the installer enables SPI with `raspi-config`.
If prompted, run `sudo reboot` and reconnect. Verify the device exists before
starting setup. Purging the application leaves this system-wide setting intact.

```sh
ls -l /dev/spidev0.0
sudo aptidetracker
```

Installation alone starts nothing. It installs OS packages, copies the app to
`/opt/aptidetracker`, and installs `/usr/local/bin/aptidetracker`. The private
`/etc/aptidetracker/config.json` starts empty. Reinstalling preserves it.
The installer skips the checkout's config and keeps the timer's enablement state.
Run the same command to upgrade. First let setup or refresh finish. The
installer refuses malformed settings and skips APT when all dependencies
are installed. If replacing files fails, it restores the previous files.
Package and SPI changes can remain after a failure.

1. Scan the first QR code to join **TideTracker-Setup**. Stay connected when
   your phone reports no internet.
2. Scan the second code or open `http://10.42.0.1:8080/` in a browser.
3. Enter your 2.4 GHz WPA2 network, latitude, longitude, NOAA user agent
   such as `TideTracker (you@email.com)`, OpenWeather One Call 3.0 key and units.
   The tracker looks up the location name and NOAA station automatically.
4. Save. If Wi-Fi activation fails, rejoin the setup network and reload the page.
   Successful activation saves the settings and closes setup. The tracker then
   attempts one refresh and exits. A data failure shows an error and exits with
   status 1. Check connectivity and credentials before rerunning.

### Automatic location and station selection

After connecting, the first refresh uses [OpenWeather reverse geocoding](https://openweathermap.org/api/geocoding-api)
for the nearest place name. It compares [NOAA station lists](https://api.tidesandcurrents.noaa.gov/mdapi/prod/)
to find the closest active water-level gauge with reference tide predictions.
Distance is straight across the Earth's surface. Check that the selected gauge
represents your waterway, especially near islands or across a peninsula.

Setup preserves saved names and stations when coordinates stay the same.
Changing coordinates in setup triggers fresh lookups on the next refresh.
To override either result, edit `location_name` or `noaa_station_id` in
`/etc/aptidetracker/config.json`. Set either to `""` to repeat its lookup.
If lookup fails, check connectivity and your API key before rerunning.
Standalone Wi-Fi setup defers lookup until the next dashboard refresh.

## Subsequent manual runs on the Pi

```sh
sudo aptidetracker                  # Refresh once with saved settings
sudo aptidetracker --setup          # Repeat onboarding, then refresh once
sudo aptidetracker --setup --console  # Print setup details instead of QR screens
```

Console mode still uses the panel for the final refresh. To test only networking
without the panel, run `cd /opt/aptidetracker && sudo python3 -m app.setup_wifi` locally.
Leave the key blank to retain a saved key. Wi-Fi credentials stay in NetworkManager.
## Automatic startup and recovery on the Pi

The first install leaves scheduling disabled. After testing the dashboard, use
a local console to enable automatic updates. **Setup takes over wlan0 and can
disconnect SSH.** Missing settings start setup immediately. The timer can also
start setup after 12 hours of repeated OpenWeather access errors (401/403),
failed Wi-Fi reconnections, or internet loss confirmed by NetworkManager and
transport failures from both providers. Provider errors alone keep retrying.
The portal waits for someone to complete setup.

```sh
sudo systemctl enable --now aptidetracker.timer
systemctl list-timers aptidetracker.timer
sudo journalctl -u aptidetracker.service -n 30
```

The timer starts 90 seconds after boot and checks deadlines about once a
minute. Each healthy service refreshes every 15 minutes. Transient requests
get up to three attempts. Failed services retry every five minutes for the
first hour, then every 30 minutes. OpenWeather access errors retry hourly.
A valid future HTTP 429 Retry-After deadline overrides the normal delay.
Manual refreshes try both services immediately.

Weather and tides update independently. A failed section shows its last good
snapshot with a cache timestamp until six hours have elapsed or local midnight,
whichever comes first. Cached tide charts retain the original time marker and
omit elapsed predictions. Without weather, night shading and solar times are
omitted. Identical images skip the physical write. Private files
`data_cache.json` and `failure_state.json` beside the config survive reboot.
Keep the Pi clock synchronized.

Use `sudo systemctl disable --now aptidetracker.timer` to stop future runs.
Let an active refresh or setup finish before upgrading or purging.

## API diagnostics on the Pi

The panel shows a brief warning for the affected section. Detailed request
and response diagnostics stay in the redacted log.

Each failed NOAA or OpenWeather attempt writes a JSON line to
`/var/log/aptidetracker/api-errors.log`. To inspect the most recent failure, run

```sh
sudo tail -n 1 /var/log/aptidetracker/api-errors.log | python3 -m json.tool
```

The file appears on the first error. Each entry includes UTC time, duration,
attempt number, request method, URL, parameters and headers, response status,
reason, headers and up to 64 KiB of body text. A missing response is recorded as
`null`. Exceptions include type, message and stack frames. Credentials are
redacted, but coordinates, station ID and the NOAA user agent may appear.
Review logs before sharing them.

For one run that also logs successful responses, use
`sudo env APTIDETRACKER_API_DEBUG=1 aptidetracker`. The installed log is
root-only and rotates at 5 MiB with five backups. Reinstalling keeps the logs.
A full purge removes them. Running from a checkout writes to the executing
user's `~/.local/state/aptidetracker/api-errors.log` instead.

## Optional Wi-Fi recovery on the Pi

Use a local console. A reconnect can interrupt SSH. With cron and NetworkManager
active and ping installed, run these commands from the repository root.

```sh
python3 scripts/install_mitigations.py --dry-run
sudo python3 scripts/install_mitigations.py
```

The preview prints the proposed schedule only. Installation does not run the
check. The installer is also available in `/opt/aptidetracker` after installing
this version. It preserves existing user crontabs and refuses to replace a
different script. The watchdog defaults to root. Use `--user sagatide` to
select a different account with permission to reconnect without prompting.

At minute zero of every even local hour, `/etc/cron.d/aptidetracker-wifi`
runs `/usr/local/bin/wifi-check.sh`. It skips the setup hotspot. If both pings
to 8.8.8.8 go unanswered, it logs the failure, disconnects wlan0, waits two
seconds and reconnects with NetworkManager. Blocked ICMP or an upstream outage
can trigger a reset even with healthy Wi-Fi. Check `journalctl -t wifi-check`
for recovery messages. This never schedules the tracker or launches setup.

Remove just this watchdog with `sudo python3 scripts/install_mitigations.py --uninstall`.
The updated full purge also removes its unmodified files. An older installed
uninstaller lacks that integration, so use the updated checkout for removal.

## Complete purge on the Pi

Stop any active tracker or setup process first. **Use a local console. Removing
the home Wi-Fi profile can disconnect SSH.** From this checkout run

```sh
sudo ./uninstall.sh --purge
```

For installations made with this version you can also run
`sudo /opt/aptidetracker/uninstall.sh --purge` without the checkout.

This removes the managed timer and service, launcher, application, cache,
failure history, private settings (including
the API key), and matching Tide Tracker home and hotspot profiles. It leaves
the source checkout alone. The installer records packages added during its
APT transaction in `/etc/aptidetracker/added-packages` across reinstalls.
Review the APT prompt before confirming. Purge stops if APT plans to change
other packages. Older installs lack this history, so their packages stay in
place. Renamed or moved NetworkManager profiles may require manual cleanup.

To remove the application, configuration and Wi-Fi profiles while retaining
all packages, run `sudo ./uninstall.sh --purge --keep-packages`. This also
removes the package history.

## Local development

To test installation and purge in WSL without sudo, use a fresh temporary
directory. Both commands skip system package, networking and SPI operations.

```sh
stage=$(mktemp -d)
./install.sh --stage "$stage"
./uninstall.sh --purge --stage "$stage"
```

From the checkout root, use `python3 -m app.run_once --help` and
`python3 -m app.setup_wifi --help` for the application commands.
See the [repository layout](docs/layout.md). The Pi installer never copies
local settings. For a fresh checkout, create a private development config
from the template if needed. The command preserves an existing file.

```sh
test -e config.json || install -m 600 config.example.json config.json
git check-ignore -v config.json
```

Only enter credentials if Git confirms the file is ignored. The example enables
`dry_run` for the tracker. API requests and Wi-Fi setup can still run.

## Offline checks in WSL

With Python 3, DejaVu Sans and dependencies from requirements.txt available, run

```sh
python3 -B -m unittest -v
```

See [PROJECT_CONTEXT.md](PROJECT_CONTEXT.md) for verification scope and Pi checks.
