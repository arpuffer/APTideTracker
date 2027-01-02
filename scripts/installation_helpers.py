"""Install, upgrade and purge Tide Tracker on Raspberry Pi OS."""
import argparse
import configparser
from contextlib import ExitStack, contextmanager
import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from uuid import UUID

# The installer and uninstaller run Python in isolated mode.
if __package__:
    from . import install_mitigations
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import install_mitigations

ROOT = Path("/")
PACKAGES = ("dnsmasq-base", "iw", "python3-qrcode", "python3-pil", "python3-requests",
            "fonts-dejavu-core", "python3-spidev", "python3-gpiozero")


MODULES = ("__init__", "api_log", "display", "errors", "location", "recovery", "run_once", "runtime",
           "setup_wifi", "tide_tracker", "weather_tides_api")
OLD_FILES = ("maintenance.py", "api_log.py", "run_once.py", "runtime.py",
             "setup_wifi.py", "tide_tracker.py", "weather_tides_api.py")
ICONS = ("01", "02", "03", "04", "09", "10", "11", "13", "50")
APP = Path("opt/aptidetracker")
LAUNCHER = Path("usr/local/bin/aptidetracker")
SETTINGS = Path("etc/aptidetracker")
UNITS = tuple(Path("etc/systemd/system") / f"aptidetracker.{kind}" for kind in ("timer", "service"))
LOGS = Path("var/log/aptidetracker")


def managed_units(root):
    """Recognize only units installed by this project."""
    return [unit for unit in UNITS if (root / unit).is_file()
            and (root / unit).read_bytes().startswith(b"# Managed by Tide Tracker Pi\n")]


def files():
    """Map checkout files to installed paths without including local credentials."""
    for unit in UNITS:
        yield Path("scripts") / unit.name, unit, 0o644
    yield Path("LICENSE"), APP / "LICENSE", 0o644
    yield Path("uninstall.sh"), APP / "uninstall.sh", 0o755
    for name, mode in (("installation_helpers.py", 0o644), ("install_mitigations.py", 0o755)):
        yield Path("scripts") / name, APP / name, mode
    for name in MODULES:
        source = Path("app") / f"{name}.py"
        yield source, APP / source, 0o644
    for name in ("__init__.py", "epdconfig.py", "epd7in5_V2.py", "DEV_Config_32.so",
                 "DEV_Config_64.so", "sysfs_gpio.so", "sysfs_software_spi.so"):
        source = Path("lib/waveshare_epd") / name
        yield source, APP / source, 0o644
    yield Path("lib/__init__.py"), APP / "lib/__init__.py", 0o644
    for code in ICONS:
        for suffix in ("d", "n"):
            name = f"{code}{suffix}.png"
            yield Path("assets/icons") / name, APP / "images/icon" / name, 0o644
    yield Path("scripts/aptidetracker"), LAUNCHER, 0o755


def check_paths(root, paths):
    """Prevent staged or live operations from following redirected targets."""
    for relative in paths:
        path = root
        for part in relative.parts:
            path = path / part
            if path.is_symlink():
                raise SystemExit(f"Refusing symlinked installation path {path}.")


@contextmanager
def installation_lock(folder):
    """Use the same directory lock as setup and refresh, including during APT."""
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(folder, os.O_DIRECTORY | os.O_RDONLY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("Stop Tide Tracker before installing or uninstalling.") from None
        yield
    finally:
        os.close(fd)


def prepare_pi(folder):
    """Check Pi prerequisites and SPI before changing any application files."""
    if subprocess.run(["systemctl", "is-active", "--quiet", "NetworkManager"]).returncode:
        raise SystemExit("NetworkManager must be active and manage wlan0.")
    spi = Path("/dev/spidev0.0")
    if not spi.exists() and not shutil.which("raspi-config"):
        raise SystemExit("SPI unavailable. Install raspi-config and rerun this installer.")
    install_packages(folder)
    subprocess.run([sys.executable, "-IB", "-c", """
import qrcode, requests, spidev, gpiozero
from PIL import Image, ImageFont
for name in ("DejaVuSans.ttf", "DejaVuSansMono.ttf"):
    ImageFont.truetype(name, 16)
Image.Resampling.NEAREST
"""], check=True)
    if not spi.exists():
        print("Enabling SPI for the Waveshare display.", flush=True)
        subprocess.run(["raspi-config", "nonint", "do_spi", "0"], check=True)
    return not spi.exists()


def replace_file(path, data, mode, rollback, cleanup):
    """Keep the previous inode until all files, including the launcher, succeed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    # Backups and replacements stay on the destination filesystem for rename.
    work = Path(cleanup.enter_context(tempfile.TemporaryDirectory(dir=path.parent)))
    if path.exists():
        os.link(path, work / "previous")
        rollback.callback(os.replace, work / "previous", path)
    else:
        rollback.callback(path.unlink, missing_ok=True)
    if data is None:
        path.unlink()
        return
    new = work / "new"
    new.write_bytes(data)
    new.chmod(mode)
    os.replace(new, path)


def install(root, source, *, staged):
    """Validate the complete payload, then publish it under the tracker lock."""
    payload = {}
    for relative, destination, mode in files():
        data = (source / relative).read_bytes()
        if relative.suffix == ".py":
            compile(data, str(relative), "exec")
        if relative.suffix == ".png" and not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise SystemExit(f"Invalid icon: {relative}")
        payload[destination] = (data, mode)

    folder = root / SETTINGS
    config = folder / "config.json"
    obsolete = [APP / name for name in OLD_FILES]
    check_paths(root, [*payload, *obsolete, SETTINGS / "config.json",
                       SETTINGS / "added-packages", LOGS])
    with installation_lock(folder):
        managed = managed_units(root)
        for unit in UNITS:
            if (root / unit).exists() and unit not in managed:
                raise SystemExit(f"Existing systemd unit is not managed by Tide Tracker: {unit}")
        if config.exists():
            try:
                settings = json.loads(config.read_text(encoding="utf-8"))
            except ValueError:
                raise SystemExit("Invalid config.json. Existing settings were left in place.") from None
            if not isinstance(settings, dict) or not isinstance(settings.get("dry_run", False), bool):
                raise SystemExit("Expected a JSON object with optional boolean dry_run.")
        if (root / LAUNCHER).exists() and not (root / APP / "uninstall.sh").is_file():
            raise SystemExit("Existing launcher has no matching Tide Tracker installation.")
        reboot = False if staged else prepare_pi(folder)
        folder.chmod(0o700)
        logs = root / LOGS
        logs.mkdir(mode=0o700, parents=True, exist_ok=True)
        logs.chmod(0o700)
        with ExitStack() as cleanup, ExitStack() as rollback:
            if not config.exists():
                replace_file(config, b"{}\n", 0o600, rollback, cleanup)
            else:
                config.chmod(0o600)
            for destination, (data, mode) in payload.items():
                replace_file(root / destination, data, mode, rollback, cleanup)
            for path in obsolete:
                if (root / path).is_file():
                    replace_file(root / path, None, 0, rollback, cleanup)
            rollback.pop_all()

    if not staged and root == ROOT:
        subprocess.run(["systemctl", "daemon-reload"], check=True)
    print(f"Installed in {root / APP}. No setup or refresh was started.")
    if reboot:
        print("Run sudo reboot before setup, then verify with ls -l /dev/spidev0.0")


def installed(*, configured_only=False):
    """Include residual config so a purge never claims pre-existing settings."""
    output = subprocess.check_output(
        ["dpkg-query", "-W", "-f=${Package}:${Architecture} ${db:Status-Status}\\n"],
        text=True)
    return {line.split()[0] for line in output.splitlines()
            if line and not line.endswith(" not-installed")
            and (not configured_only or line.endswith(" installed"))}


def recorded(folder):
    """An older installation without records has no provably new packages."""
    path = folder / "added-packages"
    return set(path.read_text().splitlines()) if path.exists() else set()


def install_packages(folder):
    """Accumulate newly installed packages across upgrades and partial failures."""
    configured = {name.split(":")[0] for name in installed(configured_only=True)}
    missing = [name for name in PACKAGES if name not in configured]
    if not missing:
        return
    subprocess.run(["apt-get", "update"], check=True)
    before = installed()
    previous = recorded(folder)
    try:
        subprocess.run(["apt-get", "install", "-y", *missing], check=True)
    finally:
        added = previous | (installed() - before)
        with tempfile.TemporaryDirectory(dir=folder) as work:
            temp = Path(work) / "added-packages"
            temp.write_text("".join(name + "\n" for name in sorted(added)))
            temp.replace(folder / "added-packages")


def purge_packages(folder):
    """Refuse plans that would modify packages outside our installation."""
    targets = recorded(folder) & installed()
    if not targets:
        print("No recorded packages to remove.")
        return
    command = ["apt-get", "purge", *sorted(targets)]
    plan = subprocess.check_output(["apt-get", "-s", *command[1:]], text=True,
                                   env={**os.environ, "LC_ALL": "C"})
    allowed = targets | {name.split(":")[0] for name in targets}
    for line in plan.splitlines():
        if line.startswith(("Inst ", "Conf ")) or (
                line.startswith(("Remv ", "Purg ")) and line.split()[1] not in allowed):
            raise SystemExit("APT would change other packages. Retry with --purge --keep-packages.")
    # Retain APT's confirmation so the operator can review the final package list.
    subprocess.run(command, check=True)


def profiles(root):
    """Identify even unloaded keyfiles by the generated filename, UUID and ID."""
    for base, name in (("etc", "Home"), ("run", "Setup")):
        directory = root / base / "NetworkManager/system-connections"
        for path in directory.glob("tide-*.nmconnection"):
            if path.is_symlink():
                continue
            uid = path.stem[5:]
            try:
                if str(UUID(uid)) != uid:
                    continue
            except ValueError:
                continue
            profile = configparser.ConfigParser(interpolation=None, strict=False)
            try:
                profile.read(path, encoding="utf-8")
            except (configparser.Error, UnicodeError):
                raise SystemExit(f"Cannot verify profile {path.name}") from None
            if (profile.get("connection", "uuid", fallback=None) == uid and
                    profile.get("connection", "id", fallback=None) == "TideTracker-" + name):
                yield uid, path


def purge(root, keep_packages=False, *, staged=False):
    """Hold the same lock as the launcher while removing installed resources."""
    folder = root / SETTINGS
    app = root / APP
    logs = root / LOGS
    launcher = root / LAUNCHER
    check_paths(root, [*UNITS, SETTINGS, APP, LOGS, LAUNCHER, SETTINGS / "added-packages"])
    if launcher.exists() and not (app / "uninstall.sh").is_file():
        raise SystemExit("Existing launcher has no matching Tide Tracker installation.")
    check_paths(root, [install_mitigations.CHECK, install_mitigations.JOB,
                       Path("etc/NetworkManager/system-connections"),
                       Path("run/NetworkManager/system-connections")])
    units = managed_units(root)
    if not (folder.exists() or app.exists() or launcher.exists() or logs.exists()
            or units or any(profiles(root))):
        install_mitigations.remove(root)
        print("Tide Tracker is already absent.")
        return
    with installation_lock(folder):
        owned = list(profiles(root))
        loaded = []
        if owned and not staged:
            print("Removing Tide Tracker Wi-Fi profiles may disconnect SSH.", flush=True)
            loaded = subprocess.check_output(
                ["nmcli", "-g", "UUID", "connection", "show"], text=True).splitlines()
        if not staged and not keep_packages and recorded(folder):
            purge_packages(folder)
        elif not recorded(folder):
            print("No package history available. Leaving system packages installed.")
        install_mitigations.remove(root)
        for uid, path in owned:
            if uid in loaded:
                subprocess.run(["nmcli", "connection", "delete", "uuid", uid], check=True)
            path.unlink(missing_ok=True)
        if not staged and root == ROOT and UNITS[0] in units:
            subprocess.run(["systemctl", "disable", "--now", "aptidetracker.timer"], check=True)
        for unit in units:
            (root / unit).unlink(missing_ok=True)
        if units and not staged and root == ROOT:
            subprocess.run(["systemctl", "daemon-reload"], check=True)
        launcher.unlink(missing_ok=True)
        if app.exists():
            shutil.rmtree(app)
        if logs.exists():
            shutil.rmtree(logs)
        shutil.rmtree(folder)
    print("Tide Tracker purged.")


def main():
    """Keep staged installs separate from privileged Pi operations."""
    action, *options = sys.argv[1:] or [None]
    if action not in ("--install", "--uninstall"):
        raise SystemExit("Use install.sh or uninstall.sh.")
    installing = action == "--install"
    parser = argparse.ArgumentParser(prog="install.sh" if installing else "uninstall.sh")
    parser.add_argument("--stage", help="Use a test root without system changes")
    if not installing:
        parser.add_argument("--purge", action="store_true", required=True,
                            help="Remove tracker, settings, Wi-Fi profiles and recorded dependencies")
        parser.add_argument("--keep-packages", action="store_true", help="Leave APT packages installed")
    args = parser.parse_args(options)
    helper = Path(__file__).resolve()
    staged = args.stage is not None
    root = ROOT
    if staged:
        root = Path(args.stage).resolve()
        if not args.stage.strip() or root == ROOT:
            parser.error("Use a nonempty test directory outside the filesystem root.")
    elif os.geteuid():
        parser.error("Run with sudo on the Pi.")
    if installing:
        install(root, helper.parents[1], staged=staged)
    else:
        if helper.parent.name != "scripts" and helper.parent != root / APP:
            parser.error("For a staged copy, specify its test root with --stage.")
        purge(root, args.keep_packages, staged=staged)


if __name__ == "__main__":
    try:
        main()
    except (OSError, SyntaxError, subprocess.SubprocessError) as exc:
        raise SystemExit(f"Tide Tracker maintenance failed: {exc}") from None
