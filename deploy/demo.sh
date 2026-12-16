#!/bin/bash
# Run on the Mac. Closing this terminal ends the private, disposable demonstration.
set -euo pipefail
session=/tmp/applyweek-frontend-$(id -u)
options=(-o StrictHostKeyChecking=yes)
if [[ -S "$session" ]]; then options+=(-S "$session"); fi
echo "Temporary preview. Use a private browser window and invented accounts only."
echo "Keep this tab open. Press Control-C to stop and discard the preview."
exec ssh "${options[@]}" -o UpdateHostKeys=no \
    -o ExitOnForwardFailure=yes -tt -L 127.0.0.1:8091:127.0.0.1:8091 \
    aiden_shal@192.168.64.7 'cd ~/git/applyweek-rollout && python3 -Bu tests/stack_lab.py --demo'
