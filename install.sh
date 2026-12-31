#!/bin/sh
# Keep relative --stage destinations relative to the caller.
set -eu
exec /usr/bin/python3 -IB "$(dirname "$0")/scripts/installation_helpers.py" --install "$@"
