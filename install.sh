#!/bin/sh
# Run with sudo on Raspberry Pi OS. --stage copies files only for local tests.
set -eu
cd "$(dirname "$0")"
prefix=
if [ "$#" -eq 2 ] && [ "$1" = --stage ] && [ -n "$2" ] && [ "$2" != / ]; then
    prefix=$2
elif [ "$#" -ne 0 ] || [ "$(id -u)" -ne 0 ]; then
    echo "Usage: sudo ./install.sh" >&2
    exit 1
else
    systemctl is-active --quiet NetworkManager || {
        echo "NetworkManager must already manage wlan0." >&2
        exit 1
    }
    apt-get update
    install -d -m 700 /etc/aptidetracker
    /usr/bin/python3 -IB scripts/maintenance.py --install-packages
    /usr/bin/python3 -c 'import qrcode, requests, spidev, gpiozero; from PIL import Image, ImageFont; ImageFont.truetype("DejaVuSans.ttf", 16); Image.Resampling.NEAREST'
fi

app=$prefix/opt/aptidetracker
etc=$prefix/etc/aptidetracker
install -d -m 755 "$app" "$app/lib/waveshare_epd" "$app/images/icon" "$prefix/usr/local/bin"
install -d -m 700 "$etc" "$prefix/var/log/aptidetracker"
install -m 755 uninstall.sh scripts/install_mitigations.py "$app/"
install -m 644 scripts/maintenance.py app/api_log.py app/runtime.py app/run_once.py app/setup_wifi.py app/tide_tracker.py app/weather_tides_api.py LICENSE "$app/"
install -m 644 lib/waveshare_epd/*.py lib/waveshare_epd/*.so "$app/lib/waveshare_epd/"
install -m 644 assets/icons/*.png "$app/images/icon/"
# Never copy a developer's credentials or overwrite a configured installation.
if [ ! -e "$etc/config.json" ] && [ ! -L "$etc/config.json" ]; then
    (umask 077; printf '{}\n' > "$etc/config.json")
fi
install -m 755 scripts/aptidetracker "$prefix/usr/local/bin/aptidetracker"
echo "Installed in $app. No setup or refresh was started."

# Staging must never change the host's boot configuration.
if [ -z "$prefix" ] && [ ! -e /dev/spidev0.0 ]; then
    if ! command -v raspi-config >/dev/null 2>&1; then
        echo "SPI unavailable. Install raspi-config and rerun this installer." >&2
        exit 1
    fi
    echo "Enabling SPI for the Waveshare display..."
    if ! raspi-config nonint do_spi 0; then
        echo "Could not enable SPI. Check Interface Options in sudo raspi-config." >&2
        exit 1
    fi
    if [ ! -e /dev/spidev0.0 ]; then
        echo "Run sudo reboot before setup, then verify with ls -l /dev/spidev0.0"
    else
        echo "SPI is ready."
    fi
fi
