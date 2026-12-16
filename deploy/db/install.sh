#!/usr/bin/env bash
# Run the database step from the reviewed code before changing the worker.
set -euo pipefail
umask 077
exec /usr/bin/python3 -IB "$(dirname "$0")/install.py" "$@"
