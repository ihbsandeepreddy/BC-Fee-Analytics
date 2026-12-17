#!/bin/sh
# Open the Lekhaparikska BC Fee Analytics desktop app (React) in your browser (macOS / Linux).
cd "$(dirname "$0")"
if [ ! -f desktop/dist/index.html ]; then
  (cd desktop && npm install --no-audit --no-fund && npm run build) || exit 1
fi
if [ -x .venv/bin/python ]; then exec .venv/bin/python -m bcfee desktop "$@"; fi
exec python3 -m bcfee desktop "$@"
