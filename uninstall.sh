#!/bin/sh
set -eu
cd "$(dirname "$0")"
if [ -f scripts/maintenance.py ]; then
    cd scripts
fi
exec /usr/bin/python3 -IB maintenance.py "$@"
