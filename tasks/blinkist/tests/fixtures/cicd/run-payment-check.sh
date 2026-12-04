#!/usr/bin/env sh
set -eu
python="$(command -v python3 || command -v python)"
exec "$python" "$(dirname "$0")/blinkist-payment-check.py" "$@"
