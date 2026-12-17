#!/bin/sh
# Open the Lekhaparikska BC Fee Analytics dashboards (macOS / Linux).
cd "$(dirname "$0")"
if [ -x .venv/bin/python ]; then exec .venv/bin/python -m bcfee ui "$@"; fi
exec python3 -m bcfee ui "$@"
