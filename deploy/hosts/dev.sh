#!/bin/bash
# Activate the validated Dev package only. Keep the old website and unit intact.
set -euo pipefail
cd "$(dirname "$0")/../.."
[[ $EUID == 0 && $(hostname -s) == it490server && ${SUDO_USER:-} == aiden_shal ]]
[[ ${1:-} =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]
user() { runuser -u aiden_shal -- env HOME=/home/aiden_shal "$@"; }
user php tools/readiness.php dev
base=/home/aiden_shal/applyweek-deploy/dev
previous=$(readlink -e "$base/current" || true)
user python3 -B deploy/release.py stage-dev "$1"
drop=/etc/systemd/system/applyweek-dev-web.service.d
install -d -m 0755 "$drop"
if [[ ! -f "$drop/50-applyweek.conf" ]]; then
    previous=''
    printf '[Service]\nWorkingDirectory=%s/current\n' "$base" > "$drop/50-applyweek.conf"
fi
restore() {
    trap - ERR
    if [[ $previous ]]; then
        user ln -sfnT "$previous" "$base/current"
        user bash -c 'printf "%s %s\n" "$(cat "$1/current/sample/version.txt")" "$(cat "$1/current/PACKAGE_SHA256")" > "$1/last-installed"' _ "$base"
    else
        mv "$drop/50-applyweek.conf" "$drop/50-applyweek.disabled"
    fi
    systemctl daemon-reload
    systemctl restart applyweek-dev-web
    echo 'Dev website restored. Review the failed check.' >&2
    exit 1
}
trap restore ERR
systemctl daemon-reload
systemctl restart applyweek-dev-web
sleep 1
user python3 -B tests/live_smoke.py dev --version "$1" --run
user cp "$base/last-installed" "$base/smoke-passed"
trap - ERR
