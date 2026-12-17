#!/bin/bash
# Sourced by operate.sh on the Mac. This creates private reports but never installs a release.
set -euo pipefail
step="Mac certificate"
trap 'echo "Check stopped during $step. Check the last server and its service logs." >&2' ERR
test -r ../ApplyWeek-site.crt

verify_host() {
    step="Server $1 verification"
    # Keep the pinned release tree intact. Its original tools still check the retired local copy.
    if [[ $1 == 2 || $1 == 3 ]]; then
        git archive HEAD deploy/hosts/verify.sh deploy/hosts/role_check.py \
                tools/password_audit.php tools/planner_access.php |
            remote "$1" 'umask 077
                dir=$(mktemp -d "$HOME/.aw-read-check.XXXXXXXX")
                cleanup() { rm -rf -- "${dir:?}"; }
                trap cleanup EXIT
                cd "$dir"
                tar -xf -
                bash deploy/hosts/verify.sh '"$1 $version" -T
        return
    fi
    remote "$1" "bash deploy/hosts/verify.sh $1 $version" -T
}
for id in 1 2 3 4; do verify_host "$id"; done

step="Mac HTTPS"
site=https://100.86.240.7
python3 -B tests/live_smoke.py prod --url "$site" --ca ../ApplyWeek-site.crt --version "$version"
curl -q --noproxy '*' --cacert ../ApplyWeek-site.crt --max-time 10 -fsS -D - \
    -o /dev/null "$site/login.php" | grep -Ei '^X-ApplyWeek-Origin: 910[12][[:space:]]*$'
trap - ERR
echo "PASS ApplyWeek $version public pages and service checks. Check private accounts separately."
