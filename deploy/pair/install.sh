#!/usr/bin/env bash
# Optional process-level standby on the existing, healthy HTTPS frontend.
set -euo pipefail
umask 022
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
cd "$(dirname "$0")/../.."
stop() { printf 'Standby setup stopped. %s\n' "$1" >&2; exit 1; }
[[ $# == 0 && $EUID == 0 && $(hostname -s) == it490server ]] ||
    stop 'Run sudo bash deploy/pair/install.sh on Server 1.'
exec 9>/run/lock/applyweek-https.lock
flock -n 9 || stop 'Another HTTPS setup is running.'
etc=/etc/applyweek
units=/etc/systemd/system
routing=$etc/web-routing.conf
monitor=/opt/applyweek/ha/web_monitor.py
site=/etc/apache2/sites-enabled/applyweek.conf
public=/srv/applyweek/prod/published/current
origins=(applyweek-origin@9101.service applyweek-origin@9102.service)
router=applyweek-router.service

# No remote probes or changes to DNS. The public certificate must already be trusted here.
fetch() {
    curl -q --noproxy '*' --connect-to '::127.0.0.1:' --cacert "$etc/site.crt" \
        --fail --silent --max-time 6 --connect-timeout 2 "$@"
}
systemctl is-active --quiet apache2
apache2ctl configtest
[[ -L $public && -f $site && -r $etc/site.crt ]] || stop 'Install the direct HTTPS site first.'
grep -Fq "IncludeOptional $routing" "$site" || stop 'Expected the ApplyWeek gateway.'
version=$(runuser -u www-data -- cat "$public/sample/version.txt")
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || stop 'Check the release version.'
healthy() {
    [[ $(fetch https://sample.test/version.txt) == "$version" ]] &&
        fetch https://sample.test/login.php | grep -F 'Login | ApplyWeek' >/dev/null
}
direct() {
    local headers
    healthy || return 1
    headers=$(fetch -D - -o /dev/null https://sample.test/login.php) || return 1
    ! grep -qi '^X-ApplyWeek-Origin:' <<<"$headers"
}
direct || stop 'The direct HTTPS site must pass first.'
[[ -z $(ss -lntH 'sport = :9101 or sport = :9102') ]] || stop 'An origin port is in use.'
for path in "$etc" /opt/applyweek /opt/applyweek/ha "$units/apache2.service.d" "$units/$router.d"; do
    [[ ! -L $path ]] || stop "Unexpected directory link at $path."
    if [[ -e $path ]]; then
        mode=$(stat -c %a "$path")
        [[ -d $path && $(stat -c %U "$path") == root ]] && (( (8#$mode & 022) == 0 )) ||
            stop "Expected an administrator-owned directory at $path."
    fi
done
for unit in "$router" "${origins[@]}"; do
    [[ $(systemctl show "$unit" -p LoadState --value) == not-found ]] ||
        stop "Review the existing $unit first."
done
files=("$etc/origin.conf" "$monitor" "$units/applyweek-origin@.service" "$units/$router"
       "$units/$router.d/80-applyweek-pair.conf" "$units/apache2.service.d/80-applyweek-pair.conf")
for path in "${files[@]}" "$routing"; do
    [[ ! -e $path && ! -L $path ]] || stop "Keep the existing $path for manual review."
done
# Keep the monitor separate from the website and its credentials.
if ! id applyweek-router >/dev/null 2>&1; then
    useradd --system --no-create-home --user-group --shell /usr/sbin/nologin applyweek-router
fi
[[ $(id -gn applyweek-router) == applyweek-router &&
   $(getent passwd applyweek-router | cut -d: -f7) == /usr/sbin/nologin ]] ||
    stop 'Review the existing monitor account.'
[[ ! -e /run/applyweek-route-map && ! -L /run/applyweek-route-map ]] ||
    stop 'Review the existing route directory.'
modules=$(apache2ctl -M)
restore() {
    result=$?
    trap - EXIT HUP INT TERM
    set +e
    printf 'Restoring direct HTTPS.\n' >&2
    rm -f -- "$routing"
    for mod in proxy_http proxy rewrite; do
        if [[ $modules != *"${mod}_module "* ]]; then a2dismod "$mod"; fi
    done
    if apache2ctl configtest && systemctl reload apache2; then
        for attempt in {1..6}; do
            if direct; then
                systemctl disable --now "$router" "${origins[@]}"
                rm -f -- "${files[@]}"
                systemctl daemon-reload
                exit "$result"
            fi
            sleep 1
        done
    fi
    printf 'Check the Apache journal before stopping the standby services.\n' >&2
    exit 1
}
trap restore EXIT
trap 'exit 1' HUP INT TERM
install -m 0644 deploy/pair/origin.conf "$etc/origin.conf"
install -D -m 0644 ha/web_monitor.py "$monitor"
install -m 0644 systemd/applyweek-origin@.service "systemd/$router" "$units/"
install -D -m 0644 deploy/pair/router.conf "$units/$router.d/80-applyweek-pair.conf"
install -D -m 0644 deploy/pair/gateway.conf "$units/apache2.service.d/80-applyweek-pair.conf"
systemctl daemon-reload
systemctl start "${origins[@]}" "$router"
for port in 9101 9102; do
    [[ $(fetch "http://127.0.0.1:$port/version.txt") == "$version" ]]
    fetch "http://127.0.0.1:$port/login.php" | grep -F 'Login | ApplyWeek' >/dev/null
done
# Apache must have an active route before switching traffic, including after reboot.
for attempt in {1..8}; do
    grep -Eq '^active (one|two)$' /run/applyweek-route-map/routes && break
    sleep 1
done
grep -Eq '^active (one|two)$' /run/applyweek-route-map/routes
# The route contains only a role name. Apache may read it but cannot edit it.
runuser -u www-data -- grep -Eq '^active (one|two)$' /run/applyweek-route-map/routes
if runuser -u www-data -- test -w /run/applyweek-route-map; then
    stop 'Apache must not be able to edit the route directory.'
fi
echo 'PASS Apache can read the selected origin before switching traffic.'
a2enmod rewrite proxy proxy_http
install -m 0644 ha/web-routing.conf "$routing"
apache2ctl configtest
systemctl reload apache2
for attempt in {1..6}; do
    if healthy && fetch -D - -o /dev/null https://sample.test/login.php |
        grep -Ei '^X-ApplyWeek-Origin: 910[12][[:space:]]*$' >/dev/null; then
        for unit in "${origins[@]}" "$router"; do systemctl is-active --quiet "$unit"; done
        systemctl enable "${origins[@]}" "$router"
        trap - EXIT HUP INT TERM
        printf 'PASS HTTPS gateway and both local Apache origins at version %s\n' "$version"
        cat /run/applyweek-route-map/routes
        exit 0
    fi
    sleep 1
done
stop 'Gateway did not confirm routing through a healthy origin.'
