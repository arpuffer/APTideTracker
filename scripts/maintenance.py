"""Track Pi package additions and remove the installed Tide Tracker."""
import argparse
import configparser
import fcntl
import os
from pathlib import Path
import shutil
import subprocess
import sys
from uuid import UUID

# The installer and uninstaller run Python in isolated mode.
if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import install_mitigations

ROOT = Path("/")
PACKAGES = ("dnsmasq-base", "iw", "python3-qrcode", "python3-pil", "python3-requests",
            "fonts-dejavu-core", "python3-spidev", "python3-gpiozero")


def installed():
    """Include residual config so a purge never claims pre-existing settings."""
    output = subprocess.check_output(
        ["dpkg-query", "-W", "-f=${Package}:${Architecture} ${db:Status-Status}\\n"],
        text=True)
    return {line.split()[0] for line in output.splitlines()
            if line and not line.endswith(" not-installed")}


def recorded(folder):
    """An older installation without records has no provably new packages."""
    path = folder / "added-packages"
    return set(path.read_text().splitlines()) if path.exists() else set()


def install_packages(folder):
    """Accumulate newly installed packages across upgrades and partial failures."""
    before = installed()
    previous = recorded(folder)
    try:
        subprocess.run(["apt-get", "install", "-y", *PACKAGES], check=True)
    finally:
        added = previous | (installed() - before)
        temp = folder / "added-packages.tmp"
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


def purge(root, keep_packages=False):
    """Hold the same lock as the launcher while removing installed resources."""
    folder = root / "etc/aptidetracker"
    app = root / "opt/aptidetracker"
    logs = root / "var/log/aptidetracker"
    launcher = root / "usr/local/bin/aptidetracker"
    if folder.is_symlink() or app.is_symlink() or logs.is_symlink():
        raise SystemExit("Refusing to remove a symlinked installation.")
    if not (folder.exists() or app.exists() or launcher.exists() or logs.exists()):
        install_mitigations.remove(root)
        print("Tide Tracker is already absent.")
        return
    folder.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(folder, os.O_DIRECTORY | os.O_RDONLY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("Stop Tide Tracker before uninstalling.") from None
        owned = list(profiles(root))
        if owned:
            print("Removing Tide Tracker Wi-Fi profiles may disconnect SSH.", flush=True)
            loaded = subprocess.check_output(
                ["nmcli", "-g", "UUID", "connection", "show"], text=True).splitlines()
        if not keep_packages and recorded(folder):
            purge_packages(folder)
        elif not recorded(folder):
            print("No package history available. Leaving system packages installed.")
        install_mitigations.remove(root)
        for uid, path in owned:
            if uid in loaded:
                subprocess.run(["nmcli", "connection", "delete", "uuid", uid], check=True)
            path.unlink(missing_ok=True)
        launcher.unlink(missing_ok=True)
        if app.exists():
            shutil.rmtree(app)
        if logs.exists():
            shutil.rmtree(logs)
        shutil.rmtree(folder)
    finally:
        os.close(fd)
    print("Tide Tracker purged.")


def main():
    """Require an explicit purge request and root privileges."""
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--purge", action="store_true", help="Remove app, settings, Wi-Fi profiles and recorded dependencies")
    action.add_argument("--install-packages", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--keep-packages", action="store_true", help="Leave APT packages installed")
    args = parser.parse_args()
    if os.geteuid():
        parser.error("Run with sudo on the Pi")
    if args.install_packages:
        install_packages(ROOT / "etc/aptidetracker")
    else:
        purge(ROOT, args.keep_packages)


if __name__ == "__main__":
    main()
