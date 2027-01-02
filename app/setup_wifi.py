#!/usr/bin/env python3
"""One-shot Tide Tracker setup on Raspberry Pi OS with NetworkManager.

Run sudo python3 -m app.setup_wifi locally. Switching wlan0 drops Wi-Fi SSH.
Join the printed network, then open http://10.42.0.1:8080/ manually.
The optional --display flag needs iw, qrcode, Pillow and the project EPD driver.
Keep config.json out of commits once it contains real credentials.
"""

import argparse
import os
import re
import secrets
import shutil
import socket
import subprocess
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from html import escape
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs

from . import runtime
from .errors import DisplayError, NetworkSetupError, TrackerError

IP, PORT = "10.42.0.1", 8080
URL = f"http://{IP}:{PORT}"
SSID = "TideTracker-Setup"
KEY = "openweather_api_key"
COORDINATES = {"latitude": (90, "47.6062"), "longitude": (180, "-122.3321")}
FIELDS = {
    "latitude": "Latitude",
    "longitude": "Longitude",
    "noaa_user_agent": "NOAA user agent",
    KEY: "OpenWeather API key",
}


def validate(form: dict[str, str], old: runtime.Config) -> tuple[str, str, runtime.Config]:
    """Validate Wi-Fi credentials and the submitted settings."""
    network, password = form.get("ssid", ""), form.get("password", "")
    if not 1 <= len(network.encode()) <= 32 or not network.isprintable():
        raise ValueError("Enter a Wi-Fi name of 1–32 bytes.")
    if not (8 <= len(password) <= 63 and password.isascii() and password.isprintable()):
        raise ValueError("Use an 8–63 character printable ASCII WPA2 passphrase.")
    return network, password, settings(form, old)


def settings(form: dict[str, str], old: runtime.Config) -> runtime.Config:
    """Validate application settings independently of the home credentials."""
    data = old.copy()
    for name, label in FIELDS.items():
        value = form.get(name, "").strip()
        if name == KEY and not value:
            value = old.get(KEY, "")
        if name == "noaa_user_agent" and not value.isascii():
            raise ValueError("Use ASCII characters for the NOAA user agent.")
        if not isinstance(value, str) or not value or len(value) > 512 or not value.isprintable():
            raise ValueError(f"Check {label}.")
        data[name] = value
    for name, (limit, example) in COORDINATES.items():
        try:
            valid = -limit <= float(data[name]) <= limit
        except ValueError:
            valid = False
        if not valid:
            raise ValueError(f"Enter {name} between -{limit} and {limit}, e.g. {example}.")
    if form.get("units") not in ("imperial", "metric"):
        raise ValueError("Select units.")
    # A new location needs fresh lookups, including on pre-lookup installations.
    try:
        moved = any(float(old[key]) != float(data[key]) for key in COORDINATES)
    except (KeyError, TypeError, ValueError):
        moved = True
    if moved:
        for key in ("location_name", "noaa_station_id", "location_lookup"):
            data.pop(key, None)
    data["units"] = form["units"]
    return data


def page(data: runtime.Config, token: str, error: str = "") -> str:
    """Render locally without sending stored secrets to the browser."""
    body = """<!doctype html><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<title>Tide Tracker setup</title>
<style>
body{max-width:26rem;margin:auto;padding:1rem;font:16px system-ui;color:#123746}
label{display:block;margin:1rem 0}input,select,button{display:block;width:100%;
box-sizing:border-box;padding:.65rem;font:inherit;margin-top:.3rem;
border:1px solid #789;border-radius:.4rem}button{background:#075965;color:white}
strong{color:#a22}h2{font-size:1.15rem;margin-top:1.8rem}
</style><h1>Tide Tracker</h1>"""
    body += f'<strong>{escape(error)}</strong><form method="post" autocomplete="off">'
    body += f'<input type=hidden name=token value="{token}">'
    body += """<h2>Home Wi-Fi</h2>
<label>Network name<input required name=ssid maxlength=32></label>
<label>Password<input type=password name=password required minlength=8
maxlength=63 autocomplete=new-password></label><h2>Location and weather</h2>
<p>Use decimal degrees without ° or compass letters.
Use negative numbers for south and west.</p>"""
    for name, label in FIELDS.items():
        if name == KEY:
            attrs = 'type=password autocomplete=new-password'
            attrs += ' placeholder="Leave blank to keep current key"' if data.get(KEY) else " required"
        else:
            attrs = f'required value="{escape(str(data.get(name, "")))}"'
        if name == "noaa_user_agent":
            attrs += ' placeholder="TideTracker (you@email.com)"'
        elif name in COORDINATES:
            limit, example = COORDINATES[name]
            label += f" (−{limit} to {limit})"
            attrs += f' type="number" step="any" min="-{limit}" max="{limit}" placeholder="{example}"'
        body += f'<label>{label}<input name="{name}" {attrs}></label>'
    body += '<label>Units<select name=units>'
    for unit in ("imperial", "metric"):
        selected = " selected" if data.get("units") == unit else ""
        body += f'<option value="{unit}"{selected}>{unit.title()}</option>'
    return body + """</select></label><p>The setup network will disconnect while
the Pi tests Wi-Fi. Rejoin it if it returns.</p>
<button>Save and connect</button></form>"""


class Handler(BaseHTTPRequestHandler):
    """Accept only same-origin, size-limited form submissions."""

    def log_message(self, *args):
        """Suppress HTTP logs."""
        # Never log request URLs or untrusted form content.
        pass

    def reply(self, html, status=200):
        """Send a non-cacheable HTML page."""
        payload = html.encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; style-src 'unsafe-inline'; "
                         "form-action 'self'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        """Serve only the configuration page."""
        if self.path != "/" or self.headers.get("Host") != f"{IP}:{PORT}":
            return self.reply("Unknown address", 404)
        self.reply(page(self.server.data, self.server.token, self.server.error))

    def do_POST(self):
        """Validate a submission before leaving hotspot mode."""
        if (self.path != "/" or self.headers.get("Host") != f"{IP}:{PORT}"
                or self.headers.get("Origin", URL) != URL
                or self.headers.get_content_type() != "application/x-www-form-urlencoded"):
            return self.reply("Invalid request", 403)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 16384:
                raise ValueError
            raw = self.rfile.read(size)
            if len(raw) != size:
                raise ValueError
            values = parse_qs(raw.decode(), keep_blank_values=True, max_num_fields=16)
            form = {k: v[0] for k, v in values.items()}
        except ValueError:
            return self.reply("Invalid form", 400)
        if not secrets.compare_digest(form.get("token", "").encode(), self.server.token.encode()):
            return self.reply("Reload the setup page.", 403)
        try:
            result = validate(form, self.server.data)
        except ValueError as exc:
            return self.reply(page(self.server.data, self.server.token, str(exc)), 400)
        self.reply("<h2>Connecting...</h2>Setup will close on success. "
                   "If the setup network returns, reconnect and reload the page.")
        self.server.result = result


class Portal(HTTPServer):
    """Restrict incoming requests to wlan0, even when Ethernet is connected."""

    def server_bind(self):
        """Bind exclusively to the setup interface."""
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, b"wlan0\0")
        super().server_bind()

    def get_request(self):
        """Bound the wait for incomplete requests."""
        client, address = super().get_request()
        client.settimeout(6)
        return client, address


def nm(*args: str) -> None:
    """Only pass profile IDs and paths to nmcli, never passwords."""
    subprocess.run(["nmcli", "--wait", "35", *args], check=True, timeout=45,
                   stdout=subprocess.DEVNULL)


def profile(network: str, password: str, hotspot: bool = False) -> tuple[str, Path]:
    """Load a private NetworkManager keyfile with autoconnect initially disabled."""
    uid = str(uuid.uuid4())
    folder = Path("/run" if hotspot else "/etc") / "NetworkManager/system-connections"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = folder / f"tide-{uid}.nmconnection"
    # Byte lists preserve spaces and punctuation in SSIDs. GLib keyfiles
    # interpret backslash escapes and otherwise strip leading whitespace.
    encoded = "".join(f"{b};" for b in network.encode())
    psk = password.replace("\\", "\\\\").replace(" ", "\\s")
    mode = "ap\nband=bg" if hotspot else "infrastructure"
    ipv4 = f"shared\naddress1={IP}/24" if hotspot else "auto"
    # The Zero 2 W test AP accepted both clients with PMF disabled (1).
    pmf = "pmf=1" if hotspot else ""
    contents = f"""[connection]
id=TideTracker-{'Setup' if hotspot else 'Home'}
uuid={uid}
type=wifi
interface-name=wlan0
autoconnect=false

[wifi]
mode={mode}
ssid={encoded}

[wifi-security]
key-mgmt=wpa-psk
proto=rsn;
{pmf}
psk={psk}

[ipv4]
method={ipv4}

[ipv6]
method={'disabled' if hotspot else 'auto'}
"""
    try:
        with path.open("x", encoding="utf-8") as out:
            out.write(contents)
        nm("connection", "load", str(path))
        return uid, path
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def remove_profile(item: tuple[str, Path]) -> None:
    """Remove only a profile created by this invocation."""
    uid, path = item
    try:
        nm("connection", "delete", "uuid", uid)
    finally:
        path.unlink(missing_ok=True)


def connected_device(current: str | None) -> str | None:
    """Keep the same client on screen until it leaves, even if others join."""
    try:
        stations = subprocess.check_output(
            ["iw", "dev", "wlan0", "station", "dump"], text=True, timeout=3,
            env={**os.environ, "LC_ALL": "C"})
    except subprocess.SubprocessError:
        # A transient driver failure is not evidence of a disconnect.
        return current
    clients = []
    for entry in re.split(r"(?m)^Station\s+", stations)[1:]:
        mac = entry.split(maxsplit=1)[0]
        if not re.fullmatch(r"(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}", mac):
            continue
        # Some drivers omit these flags. Reject explicit pending handshakes.
        if not re.search(r"(?im)^\s*(?:authorized|associated):\s*no\b", entry):
            clients.append(mac.upper())
    return current if current in clients else next(iter(clients), None)


def serve_setup(server: Portal, password: str | None) -> None:
    """Poll Wi-Fi independently of HTTP traffic. Only refresh on state changes."""
    if not password:
        while server.result is None:
            server.handle_request()
        return

    server.timeout = 1
    current = None
    # The panel takes several seconds to refresh. Keep serving the page meanwhile.
    with ThreadPoolExecutor(max_workers=1) as worker:
        refresh = worker.submit(display, password, current)
        next_check = 0
        while server.result is None:
            if refresh.done() and time.monotonic() >= next_check:
                refresh.result()  # Surface hardware errors in the main thread.
                device = connected_device(current)
                if device != current:
                    current = device
                    refresh = worker.submit(display, password, current)
                next_check = time.monotonic() + 1
            server.handle_request()
        refresh.result()


def display(password: str | None, device: str | None = None) -> None:
    """Show one scannable action at a time, or clear the panel on exit."""
    import qrcode
    from PIL import Image, ImageDraw
    from .display import blank_canvas, font, write_panel

    canvas = blank_canvas()
    if password:
        if device:
            payload = f"{URL}/"
            heading = f"Connected to\n{device}"
            hint = f"Scan to configure\n{URL}/"
        else:
            payload = f"WIFI:T:WPA;S:{SSID};P:{password};;"
            heading = "Please connect to\nTide Tracker via Wifi"
            hint = f"Network: {SSID}\nPassword: {password}"
        qr = qrcode.QRCode(box_size=1, border=4)
        qr.add_data(payload)
        code = qr.make_image().convert("1")
        # Scale by whole modules, retaining a four-module white border.
        half = canvas.width // 2
        side = (half // code.width) * code.width
        code = code.resize((side, side), resample=Image.Resampling.NEAREST)
        canvas.paste(code, ((half-side)//2, (canvas.height-side)//2))
        draw = ImageDraw.Draw(canvas)
        for text, y, size in ((heading, 110, 33), (hint, 270, 24)):
            draw.multiline_text((408, y), text, font=font(size), fill=0, spacing=12)
    write_panel(canvas)


def main() -> None:
    """Run standalone onboarding only."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--display", action="store_true", help="Show Wi-Fi QR on e-paper")
    args = parser.parse_args()
    with runtime.exclusive():
        configure(args.display)


def configure(show_display: bool) -> None:
    """Run setup under the caller's exclusive lock."""
    if not hasattr(os, "geteuid") or os.geteuid():
        raise SystemExit("Run with sudo on Raspberry Pi OS.")
    if show_display and not shutil.which("iw"):
        raise SystemExit("Install iw to detect connected Wi-Fi devices.")
    try:
        # Setup replaces the dashboard. A failed session must also force a redraw.
        state = runtime.CONFIG_PATH.with_name("failure_state.json")
        if show_display:
            state.unlink(missing_ok=True)
        _configure(show_display)
        state.unlink(missing_ok=True)
    except (subprocess.SubprocessError, OSError) as exc:
        raise NetworkSetupError("Wi-Fi setup failed. Check wlan0 and NetworkManager.") from exc


def _configure(show_display: bool) -> None:
    """Keep the setup hotspot available until home network activation succeeds."""
    os.umask(0o077)
    data = runtime.read_config()
    password = secrets.token_hex(8)
    if not show_display:
        if not os.isatty(1):
            raise SystemExit("Use a local terminal for console setup.")
        print(f"Join {SSID} with password {password}\nOpen {URL}/", flush=True)
    nm("radio", "wifi", "on")
    ap = profile(SSID, password, True)
    error = ""
    try:
        while True:
            nm("connection", "up", "uuid", ap[0])
            with Portal((IP, PORT), Handler) as server:
                server.data, server.error = data, error
                server.token, server.result = secrets.token_urlsafe(32), None
                serve_setup(server, password if show_display else None)
                network, secret, updated = server.result
            time.sleep(2)  # Let the browser receive the response before switching wlan0.
            home = None
            keep = False
            try:
                home = profile(network, secret)
                nm("connection", "up", "uuid", home[0])
                nm("connection", "modify", "uuid", home[0],
                   "connection.autoconnect", "yes", "connection.autoconnect-priority", "100")
                runtime.save_config(updated)
                keep = True
                print("Wi-Fi connected and config.json saved.")
                break
            except subprocess.SubprocessError:
                error = "Could not connect. Check the network name and password."
                print(error, flush=True)
            finally:
                if home and not keep:
                    remove_profile(home)
    except DisplayError:
        # Clearing a failed panel would retry the same hardware operation.
        show_display = False
        raise
    finally:
        try:
            remove_profile(ap)
        finally:
            if show_display:
                display(None)


if __name__ == "__main__":
    try:
        main()
    except TrackerError as exc:
        raise SystemExit(str(exc)) from None
    except KeyboardInterrupt:
        pass
