#!/bin/bash
# Refresh the Mac's private copy without opening a remote administration site.
set -euo pipefail
umask 077
folder=$(cd "$(dirname "$0")/../.." && pwd)
tmp=$(mktemp "$folder/.report.XXXXXXXX")
trap 'rm -f -- "$tmp"' EXIT
socket=/tmp/applyweek-frontend-$(id -u)
if [[ ! -S $socket ]]; then socket=/tmp/applyweek-web-maint-$(id -u); fi
options=(-o StrictHostKeyChecking=yes)
if [[ -S "$socket" ]]; then options+=(-S "$socket"); fi
ssh "${options[@]}" -o UpdateHostKeys=no -o ClearAllForwardings=yes \
    aiden_shal@192.168.64.7 'cd ~/git/applyweek-rollout && bash deploy/hosts/web.sh report >/dev/null && cat ~/ApplyWeek-Release.html' > "$tmp"
grep -q '^<!doctype html>' "$tmp"
grep -q 'Release overview · ApplyWeek' "$tmp"
mv -f "$tmp" "$folder/ApplyWeek-Release.html"
printf 'Report saved in %s/ApplyWeek-Release.html\n' "$folder"
