# Loaded by operate.sh finish on the Mac. SSH owns every password prompt.
# Resume from evidence on each machine, never from a local "done" flag.
phase=preflight
# The certificate covers this private Tailscale address. No new firewall rule is needed.
origin=https://100.86.240.7
stop() { echo "$1" >&2; exit 1; }
trap 'echo "Stopped during $phase. Keep the last error lines, never passwords." >&2' ERR
step() { phase=$1; printf '\n=== %s ===\n' "$phase"; }
run() { bash deploy/operate.sh "$1" "$version"; }
read_host() { remote "$1" "$2" -T; }
verify_https() {
    local public=../ApplyWeek-site.crt fetched actual
    fetched=$(read_host 1 'cat /etc/applyweek/site.crt')
    if [[ -f "$public" ]]; then
        [[ $(cat "$public") == "$fetched" ]] || { echo 'Public certificate changed. Review the fingerprint.'; return 1; }
    else
        (set -C; printf '%s\n' "$fetched" > "$public")
    fi
    openssl x509 -in "$public" -noout -fingerprint -sha256 -enddate
    actual=$(curl -q -fsS --connect-timeout 6 --max-time 12 --noproxy '*' --cacert "$public" "$origin/version.txt")
    [[ $actual == "$1" ]] || stop "HTTPS served $actual, expected $1"
    echo "PASS Mac verified HTTPS and version $actual"
}

step 'Checking all four hosts and the original package'
for i in 1 2 3 4; do read_host "$i" hostname; done
digest=$(read_host 1 "cd ~/applyweek-packages; sha256sum -c applyweek-frontend-$version.tar.gz.sha256 >/dev/null; sha256sum applyweek-frontend-$version.tar.gz | cut -c1-64")
[[ $digest =~ ^[0-9a-f]{64}$ ]] || stop 'Expected a SHA-256 digest'
if [[ $version == 1.0.12 ]]; then
    [[ $digest == 4eae446e4d549bd0e27e27f9dc01cb80d236b325a9a7caef3a83b69cbb20c51c ]] || stop 'The 1.0.12 archive changed'
fi
echo "Verified $version $digest"
current=$(read_host 1 'cat /srv/applyweek/prod/published/current/sample/version.txt 2>/dev/null || curl -fsS http://127.0.0.1/version.txt')
[[ $current =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || stop 'Could not identify the active release'
echo "Current Production release $current"
if [[ $current != "$version" ]]; then
    # Never downgrade the live site through this guided release.
    python3 -c 'import sys; sys.exit(tuple(map(int,sys.argv[1].split("."))) >= tuple(map(int,sys.argv[2].split("."))))' "$current" "$version"
    step 'Preparing Dev and enabling HTTPS on the current Production version'
    remote 2 'if [[ $(systemctl show applyweek-backend-dev -p WorkingDirectory --value) == /opt/applyweek/workers/dev.* ]]; then
        systemctl is-active applyweek-backend-dev; php tools/planner_access.php dev
    else sudo bash deploy/hosts/worker.sh dev; fi'
    remote 1 'if ! cmp -s deploy/https/applyweek.conf /etc/apache2/sites-enabled/applyweek.conf || ! test -r /etc/applyweek/site.crt; then
        sudo bash deploy/https/install.sh
    fi'
    verify_https "$current"

    step 'Starting the log publisher and nine scheduled copies'
    remote 3 'if ! systemctl is-active --quiet applyweek-snapshots.timer || ! test -f /etc/applyweek/broker-initialized; then
        sudo bash deploy/hosts/broker.sh
    fi'
    for i in 1 2 4; do
        remote "$i" 'for e in dev qa prod; do
            if ! systemctl is-active --quiet "applyweek-mirror@$e.timer"; then sudo bash deploy/hosts/mirror.sh; break; fi
        done'
    done

    for env in dev qa; do
        step "Checking $env against the candidate"
        # Reuse test evidence only if the exact package is still installed and served.
        if ! read_host 1 "cd ~/applyweek-deploy/$env; cmp -s smoke-passed last-installed; grep -Fxq '$version $digest' smoke-passed"; then
            run "$env"
        fi
        read_host 1 "php tools/readiness.php $env; python3 -B tests/live_smoke.py $env --version $version"
    done

    step 'Comparing Dev, QA and Production log checksums on all four hosts'
    # New event IDs distinguish these signups from earlier, unnumbered test events.
    remote 3 'sudo systemctl start applyweek-snapshots.service
        umask 077; sudo bash deploy/hosts/check-logs.sh > ~/.config/applyweek/checksums.json || { cat ~/.config/applyweek/checksums.json; exit 1; }'
    evidence=$(read_host 3 'cat ~/.config/applyweek/checksums.json')
    python3 -c 'import json,re,sys; d=json.loads(sys.argv[1]); sys.exit(0 if list(d)==["dev","qa","prod"] and all(re.fullmatch("[0-9a-f]{64}",x) for x in d.values()) and json.dumps(d,separators=(",",":"))==sys.argv[1] else 1)' "$evidence"
    for i in 1 2 4; do
        remote "$i" "sudo systemctl start applyweek-mirror@{dev,qa,prod}.service
            result=\$(sudo bash deploy/hosts/check-logs.sh) || { echo \"\$result\"; exit 1; }
            [[ \$result == '$evidence' ]] || { echo 'Log copies differ. Recheck after the next timer tick.'; exit 1; }
            echo 'PASS all three log copies'"
    done
    echo "$evidence"

    step 'Recording your conditional QA approval and promoting the tested archive'
    if ! read_host 1 "cd ~/applyweek-deploy/qa; grep -Fxq '$version $digest' last-good"; then
        remote 1 "cmp ~/applyweek-deploy/qa/{last-installed,smoke-passed}; python3 -B deploy/release.py approve-tested $version"
    fi
    run production
fi
step 'Confirming Production from the Mac and web server'
verify_https "$version"
remote 1 "grep -Fxq '$version $digest' /srv/applyweek/prod/published/last-installed
    python3 -B tests/live_smoke.py prod --ca /etc/applyweek/site.crt --version $version"
echo "Production web checks passed. Sign in at $origin/login.php and test Jobs, My plan and logout."
echo 'Use bash deploy/operate.sh standby after the signed-in check to start the local Apache pair.'
trap - ERR
