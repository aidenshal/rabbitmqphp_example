#!/usr/bin/env bash
set -euo pipefail
# The existing systemd .path unit watches for ~/applyweek-deploy/qa/request.
exec /usr/bin/python3 "$(dirname "$0")/../release.py" install
