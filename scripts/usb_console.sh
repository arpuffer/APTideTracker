#!/bin/bash
# Configure an authenticated USB serial login on a Raspberry Pi Zero W.
set -euo pipefail

die() {
    echo "$*" >&2
    exit 1
}

[[ $# == 1 && ( $1 == -enable || $1 == -disable ) ]] ||
    die "Usage: sudo ./usb_console.sh -enable | -disable"
(( EUID == 0 )) || die "Run with sudo on the Pi."

boot=/boot/firmware
[[ -f "$boot/config.txt" ]] || boot=/boot
config=$boot/config.txt
modules=/etc/modules-load.d/aptidetracker-usb-console.conf
unit=serial-getty@ttyGS0.service
start='# BEGIN APTideTracker USB console'
end='# END APTideTracker USB console'
[[ -f "$config" ]] || die "Cannot find Raspberry Pi boot config.txt."
[[ ! -L "$modules" ]] || die "Refusing a symlink at $modules."
if [[ -e "$modules" ]] && ! printf 'dwc2\ng_serial\n' | cmp -s - "$modules"; then
    die "Unexpected contents in $modules. Review before continuing."
fi

# Strip only our section. Never truncate the boot file on an unmatched marker.
temp=$(mktemp "$boot/.usb-console.XXXXXX")
trap 'rm -f "$temp"' EXIT
awk -v begin="$start" -v stop="$end" '
    $0 == begin { if (inside) exit 1; inside=1; next }
    $0 == stop  { if (!inside) exit 1; inside=0; next }
    !inside { print }
    END { if (inside) exit 1 }
' "$config" > "$temp" || die "Incomplete USB console block in $config."

if [[ $1 == -enable ]]; then
    if grep -Eq '(^|[ ,=])g_(ether|mass_storage|multi|hid|audio|webcam)([ ,]|$)' "$boot/cmdline.txt" ||
       systemctl is-enabled --quiet rpi-usb-gadget.service 2>/dev/null; then
        die "Another USB gadget is configured. Disable it before enabling USB serial."
    fi
    # Ignore host-mode overlays scoped to other boards in stock config.txt.
    mode=$(awk '
        /^\[/ { skip=($0 !~ /^\[(all|pi0|pi0w)\]/) }
        !skip && /^dtoverlay=dwc2(,|$)/ { print ($0 ~ /dr_mode=host/ ? "host" : "existing") }
    ' "$temp")
    [[ $mode != *host* ]] || die "An existing dwc2 overlay forces USB host mode."
    if [[ -z $mode ]]; then
        printf '%s\n' "$start" '[all]' 'dtoverlay=dwc2,dr_mode=peripheral' "$end" >> "$temp"
    fi
    mkdir -p /etc/modules-load.d
    systemctl enable "$unit"
    printf 'dwc2\ng_serial\n' > "$modules"
else
    # Leave any active console running until reboot so this session can finish.
    systemctl disable "$unit"
    rm -f "$modules"
fi

if ! cmp -s "$temp" "$config"; then
    chmod --reference="$config" "$temp"
    mv -f "$temp" "$config"
fi
echo "USB console configuration updated. Run sudo reboot to apply."
