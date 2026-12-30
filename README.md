# Tide Tracker Pi

One manual run shows weather, two upcoming forecasts, observed water levels and
today's high and low tides on a Waveshare 7.5-inch V2 monochrome panel.

## Install and run on the Pi

Use a Pi Zero W with Raspberry Pi OS Bookworm or newer, NetworkManager managing
`wlan0`, SPI enabled and the Pi time zone set to the NOAA station's local time.
Set the Wi-Fi country and enable SPI with `sudo raspi-config` if needed. Have
internet access for package installation. Stop any old tracker cron job first.

**Use a local console or independent connection. Setup takes over Wi-Fi and can
disconnect SSH.** From the repository root on the Pi, run

```sh
sudo ./install.sh
sudo aptidetracker
```

Installation alone starts nothing. It installs OS packages, copies the app to
`/opt/aptidetracker`, and installs `/usr/local/bin/aptidetracker`. The private
`/etc/aptidetracker/config.json` starts empty. Reinstalling preserves it.
The installer never copies the checkout's config or changes existing jobs.

1. Scan the first QR code to join **TideTracker-Setup**. Stay connected when
   your phone reports no internet.
2. Scan the second code or open `http://10.42.0.1:8080/` in a browser.
3. Enter your 2.4 GHz WPA2 network, location, coordinates, NOAA station ID,
   NOAA user agent (for example APTideTracker/1.0), OpenWeather One Call 3.0
   key and units. Choose a station with observations and high/low predictions.
4. Save. If Wi-Fi activation fails, rejoin the setup network and reload the page.
   Successful activation saves the settings and closes setup. The tracker then
   attempts one refresh and exits. A data failure shows an error and exits with
   status 1. Check connectivity and credentials before rerunning.

## Subsequent manual runs on the Pi

```sh
sudo aptidetracker                  # Refresh once with saved settings
sudo aptidetracker --setup          # Repeat onboarding, then refresh once
sudo aptidetracker --setup --console  # Print setup details instead of QR screens
```

Console mode still uses the panel for the final refresh. To test only networking
without the panel, run `sudo python3 /opt/aptidetracker/setup_wifi.py` locally.
Leave the key blank to retain a saved key. Wi-Fi credentials stay in NetworkManager.
No service, boot hook, scheduled job or automatic outage recovery is installed.

## Offline checks in WSL

With Python 3, DejaVu Sans and dependencies from requirements.txt available, run

```sh
python3 -B -m unittest -v
```

See [PROJECT_CONTEXT.md](PROJECT_CONTEXT.md) for verification scope and Pi checks.
