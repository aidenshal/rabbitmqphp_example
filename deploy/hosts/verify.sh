#!/bin/bash
# No sudo, configuration output, form submissions, imports or service restarts.
set -euo pipefail
role=$1
version=$2
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]
active() {
    local unit
    for unit in "$@"; do
        if ! systemctl is-active --quiet "$unit"; then
            echo "Check $unit" >&2
            return 1
        fi
    done
    echo "Active on $(hostname -s) — $*"
}
active ufw
date -u '+Host clock %F %T UTC'
if command -v chronyc >/dev/null; then
    LC_ALL=C chronyc tracking | awk '/^System time/ {print ($4+0 > 5 ? "WARNING " : "") $0}'
fi
if [[ $role != 3 ]]; then
    active applyweek-mirror@{dev,qa,prod}.timer
fi
case "$role" in
    1)
        active apache2 applyweek-router applyweek-origin@9101 applyweek-origin@9102
        active applyweek-dev-web applyweek-qa-web applyweek-qa-install.path
        grep -Ex 'active (one|two)' /run/applyweek-route-map/routes
        for port in 9101 9102; do
            served=$(curl -q --noproxy '*' --max-time 5 -fsS "http://127.0.0.1:$port/version.txt")
            [[ $served == "$version" ]]
        done
        package="$HOME/applyweek-packages/applyweek-frontend-$version.tar.gz"
        digest=$(sha256sum "$package" | cut -c1-64)
        for record in ~/applyweek-deploy/{dev,qa}/{last-installed,smoke-passed} \
                ~/applyweek-deploy/qa/last-good /srv/applyweek/prod/published/last-installed; do
            [[ $(cat "$record") == "$version $digest" ]]
        done
        echo "PASS Dev, QA approval and Production records match $version $digest"
        for env in dev qa; do
            python3 -B tests/live_smoke.py "$env" --version "$version"
            php tools/readiness.php "$env"
        done ;;
    2)
        active mysql applyweek-backend{,-dev,-qa}
        for env in dev qa prod; do php tools/planner_access.php "$env"; done
        echo 'Production password formats (counts only)'
        php tools/password_audit.php ~/git/applyweek-integration/config/private/database.ini ;;
    3)
        active rabbitmq-server applyweek-{dev,qa,prod}-logwriter applyweek-snapshots.timer
        wc -l /var/log/applyweek/{dev,qa,prod}/events.jsonl ;;
    4)
        active applyweek-collector{,@dev,@qa}.timer
        for unit in applyweek-collector{,@dev,@qa}; do
            # Forget earlier success lines when a later attempt starts.
            echo "Last journaled import for $unit"
            journalctl --no-pager -o cat -n 40 -u "$unit.service" | awk '
                /^Starting / || /^Fetched / || /^Collector target:/ {saved=""}
                /^Saved\/updated [1-9][0-9]* postings\.$/ {saved=$0}
                END {if (!saved) exit 1; print saved}'
            [[ $(systemctl show "$unit.service" -p Result --value) == success ]]
        done ;;
    *) exit 2 ;;
esac

# Check active components, separate settings and successful jobs on this host.
python3 -IB deploy/hosts/role_check.py
