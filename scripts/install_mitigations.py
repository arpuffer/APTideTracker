#!/usr/bin/env python3
"""Install or remove the optional two-hour Wi-Fi check on Raspberry Pi OS."""
import argparse
import os
from pathlib import Path
import pwd
import re
import shutil
import subprocess
import tempfile

CHECK = Path("usr/local/bin/wifi-check.sh")
JOB = Path("etc/cron.d/aptidetracker-wifi")
USER = r"[a-z_][a-z0-9_-]*"
MARKER = "# Managed by APTideTracker install_mitigations.py\n"
SCRIPT = """#!/bin/sh
# Managed by APTideTracker install_mitigations.py
# Fail closed if NetworkManager cannot identify the active profile.
skip_setup() {
    profile=$(nmcli -g GENERAL.CONNECTION device show wlan0) || exit 1
    [ "$profile" != "TideTracker-Setup" ] || exit 0
}
skip_setup
ping -c 2 -W 3 8.8.8.8 >/dev/null 2>&1
case $? in
    0) exit 0 ;;
    1) ;;  # No replies
    *) logger -t wifi-check "Ping command failed, leaving wlan0 alone"; exit 1 ;;
esac
# Setup may have started while waiting for ping.
skip_setup
logger -t wifi-check "Ping failed, reconnecting wlan0"
nmcli --wait 15 device disconnect wlan0 || logger -t wifi-check "Disconnect failed or already disconnected"
sleep 2
skip_setup
nmcli --wait 35 device connect wlan0 || {
    logger -t wifi-check "Reconnect failed"
    exit 1
}
"""


def schedule(user):
    """Use the Pi's local cron clock and an explicit command search path."""
    return (MARKER + "PATH=/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin\n"
            + f"0 */2 * * * {user} /{CHECK}\n")


def duplicate(root, user):
    """Check the selected user's and system schedules without printing them."""
    result = subprocess.run(["crontab", "-u", user, "-l"], text=True, capture_output=True,
                            env={**os.environ, "LC_ALL": "C"})
    if result.returncode and result.stderr.strip() != f"no crontab for {user}":
        raise SystemExit("Could not inspect the user's crontab.")
    lines = result.stdout.splitlines()
    for path in [root / "etc/crontab", *(root / JOB.parent).iterdir()]:
        if path != root / JOB and path.is_file() and re.fullmatch(r"[\w-]+", path.name):
            lines.extend(path.read_text(errors="replace").splitlines())
    return any(f"/{CHECK}" in line for line in lines if not line.lstrip().startswith("#"))


def publish(path, data):
    """Publish a complete file without overwriting an existing destination."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".wifi-", mode="w") as temp:
        temp.write(data)
        temp.flush()
        os.fchmod(temp.fileno(), 0o755 if path.name == CHECK.name else 0o644)
        os.link(temp.name, path)


def install(root, user):
    """Keep existing scripts and schedules intact, including earlier Pi jobs."""
    check, job = root / CHECK, root / JOB
    if check.is_symlink() or job.is_symlink():
        raise SystemExit("Refusing a symlinked Wi-Fi script or schedule.")
    if job.exists() and job.read_text() != schedule(user):
        raise SystemExit(f"Existing schedule differs. Review {job}.")
    if check.exists() and check.read_text() != SCRIPT:
        raise SystemExit(f"Keeping existing {check}. Review its hotspot guard before scheduling.")
    if duplicate(root, user):
        print("Existing Wi-Fi schedule found. No changes made.")
        return
    created = not check.exists()
    if created:
        publish(check, SCRIPT)
    try:
        if not job.exists():
            publish(job, schedule(user))
    except BaseException:
        if created:
            check.unlink()
        raise
    print(f"Wi-Fi check scheduled every two hours as {user}. No check was run.")


def remove(root):
    """Remove only unmodified files created by this installer."""
    check, job = root / CHECK, root / JOB
    pattern = re.escape(schedule("ACCOUNT")).replace("ACCOUNT", USER)
    if job.is_symlink() or (job.exists() and not re.fullmatch(pattern, job.read_text())):
        print("Keeping unrecognized Wi-Fi schedule and script.")
        return
    if job.exists():
        job.unlink()
        print("Removed Wi-Fi schedule.")
    if check.is_file() and not check.is_symlink() and check.read_bytes() == SCRIPT.encode():
        check.unlink()
        print("Removed Wi-Fi check script.")


def main():
    """Validate prerequisites without running the connectivity check."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--user", default="root", help="Cron account (default root)")
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--dry-run", action="store_true", help="Show intended schedule only")
    actions.add_argument("--uninstall", action="store_true", help="Remove the watchdog only")
    args = parser.parse_args()
    if not re.fullmatch(USER, args.user):
        parser.error("Invalid Pi account name.")
    if args.dry_run:
        print(schedule(args.user), end="")
        return
    if os.geteuid():
        parser.error("Use sudo on the Pi.")
    root = Path("/")
    if args.uninstall:
        remove(root)
        return
    try:
        account = pwd.getpwnam(args.user)
    except KeyError:
        parser.error("Account missing. Specify --user.")
    if not account.pw_uid and args.user != "root":
        parser.error("Use root explicitly for UID 0.")
    for tool in ("crontab", "nmcli", "ping", "logger", "systemctl"):
        if not shutil.which(tool):
            parser.error(f"Missing required command {tool}.")
    for service in ("cron", "NetworkManager"):
        if subprocess.run(["systemctl", "is-active", "--quiet", service]).returncode:
            parser.error(f"Start {service} first.")
    install(root, args.user)
    if args.user != "root":
        print("Verify the cron account has permission to reconnect wlan0 without a prompt.")


if __name__ == "__main__":
    main()
