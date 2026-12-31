#!/bin/sh
set -eu
base=$(dirname "$0")
if [ -f "$base/scripts/installation_helpers.py" ]; then
    base="$base/scripts"
fi
exec /usr/bin/python3 -IB "$base/installation_helpers.py" --uninstall "$@"
