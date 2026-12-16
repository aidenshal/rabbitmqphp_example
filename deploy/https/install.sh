#!/usr/bin/env bash
# Server 1 only. Keep serving the current version while changing HTTP to HTTPS.
set -euo pipefail
umask 077
export PATH=/usr/sbin:/usr/bin:/sbin:/bin

stop() { printf 'HTTPS setup stopped. %s\n' "$1" >&2; exit 1; }
[[ $EUID == 0 && $# == 0 ]] || stop 'Use sudo bash deploy/https/install.sh'
[[ $(hostname -s) == it490server ]] || stop 'Run this only on the web server.'
src=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
etc=/etc/applyweek
tls=$etc/tls
prod=/srv/applyweek/prod
old=$prod/releases/1.0.10
public=$prod/published
available=/etc/apache2/sites-available
enabled=/etc/apache2/sites-enabled
site=applyweek.conf
legacy=001-sample.conf
exec 9>/run/lock/applyweek-https.lock
flock -n 9 || stop 'Another HTTPS setup is running.'

# Send checks to this Apache instance even when the classroom hostname has no DNS.
fetch() {
    curl -q --noproxy '*' --silent --fail --connect-timeout 2 --max-time 6 \
        --connect-to '::127.0.0.1:' "$@"
}
systemctl is-active --quiet apache2 || stop 'Apache must already be running.'
apache2ctl configtest
modules=$(apache2ctl -M)
for mod in php alias dir; do
    [[ $modules == *"${mod}_module "* ]] || stop "Missing Apache module $mod."
done
hosts=("$enabled"/*.conf)
[[ ${#hosts[@]} == 1 && -L ${hosts[0]} ]] || stop 'Expected one enabled site.'
before=$(basename "${hosts[0]}")
[[ $before == "$legacy" || $before == "$site" ]] || stop 'Unexpected site name.'
[[ $(readlink -e "${hosts[0]}") == "$available/$before" ]] || stop 'Unexpected site target.'
[[ ! -L $available/$site ]] || stop 'Unexpected site configuration link.'
if [[ $before == "$legacy" ]]; then
    [[ $(fetch http://sample.test/version.txt) == 1.0.10 ]] || stop 'Check the legacy version.'
    [[ ! -e $etc/web-routing.conf ]] || stop 'Set up the direct site before optional routing.'
    [[ $modules == *'ssl_module '* || -z $(ss -lntH 'sport = :443') ]] || stop 'Port 443 in use.'
fi

# The publisher can switch releases, but cannot edit the original Apache site.
[[ -d $prod && ! -L $prod && ! -L $public ]] || stop 'Unexpected publication path.'
if [[ ! -e $public ]]; then
    [[ $before == "$legacy" ]] || stop 'Missing active release directory.'
    install -d -o aiden_shal -g www-data -m 2750 "$public"
fi
[[ $(stat -c '%U:%G:%a' "$public") == aiden_shal:www-data:2750 ]] || stop 'Check publisher permissions.'
if [[ $before == "$legacy" && ! -L $public/current ]]; then
    runuser -u aiden_shal -- ln -sT "$old" "$public/current"
fi
[[ -L $public/current ]] || stop 'Expected a current release link.'
release=$(readlink -e "$public/current")
if [[ $release != "$old" ]]; then
    [[ $before == "$site" && $(dirname "$release") == "$public/releases" ]] || stop 'Unexpected current release.'
fi
version=$(runuser -u www-data -- cat "$public/current/sample/version.txt")
[[ $version == "${release##*/}" && $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || stop 'Invalid version file.'
runuser -u www-data -- test -r "$public/current/sample/login.php" || stop 'Apache needs release access.'

# Generate only once. Never replace an existing key or silently change client trust.
[[ ! -L $etc && ! -L $tls && ! -L $etc/site.crt ]] || stop 'Unexpected certificate link.'
if [[ ! -e $etc ]]; then install -d -m 0755 "$etc"; fi
mode=$(stat -c %a "$etc")
[[ $(stat -c %U "$etc") == root ]] && (( (8#$mode & 022) == 0 )) ||
    stop 'Only root should control /etc/applyweek.'
if [[ ! -e $tls ]]; then
    [[ ! -e $etc/site.crt ]] || stop 'Existing public certificate needs review.'
    bash "$src/certificate.sh" "$tls"
fi
[[ $(stat -c '%U:%a' "$tls") == root:700 && ! -L $tls/site.key && ! -L $tls/site.crt ]] ||
    stop 'Use a private root-owned TLS directory.'
openssl x509 -in "$tls/site.crt" -noout -checkend 86400 || stop 'Certificate needs renewal.'
for ip in 192.168.64.7 100.86.240.7; do
    openssl verify -purpose sslserver -CAfile "$tls/site.crt" -verify_ip "$ip" "$tls/site.crt"
done
if [[ -e $etc/site.crt ]]; then
    cmp -s "$etc/site.crt" "$tls/site.crt" || stop 'Existing public certificate differs.'
else
    install -m 0644 "$tls/site.crt" "$etc/site.crt"
fi
runuser -u aiden_shal -- test -r "$etc/site.crt" || stop 'Publisher needs the public certificate.'

# Keep the old site and a private copy of any previous TLS configuration.
backup=$(mktemp -d /var/backups/applyweek-https.XXXXXXXX)
if [[ -f $available/$site ]]; then cp -p "$available/$site" "$backup/$site"; fi
restore() {
    status=$?
    trap - EXIT
    set +e
    printf 'Restoring %s. Saved settings in %s\n' "$before" "$backup" >&2
    if [[ $before == "$legacy" ]]; then
        a2dissite "$site"
        a2ensite "$legacy"
    fi
    if [[ -f $backup/$site ]]; then cp -p "$backup/$site" "$available/$site"; fi
    if [[ $modules != *'ssl_module '* ]]; then a2dismod ssl; fi
    if [[ $modules != *'socache_shmcb_module '* ]]; then a2dismod socache_shmcb; fi
    if ! apache2ctl configtest || ! systemctl reload-or-restart apache2; then
        printf 'The previous site needs administrator attention. Check the Apache journal.\n' >&2
    fi
    exit "$status"
}
trap restore EXIT
trap 'exit 1' HUP INT TERM
install -m 0644 "$src/applyweek.conf" "$available/$site"
a2enmod ssl
if [[ $before == "$legacy" ]]; then
    a2dissite "$legacy"
    a2ensite "$site"
fi
apache2ctl configtest
systemctl reload apache2

healthy() {
    local origin redirect
    for origin in sample.test 192.168.64.7 100.86.240.7; do
        redirect=$(fetch -o /dev/null -w '%{http_code} %{redirect_url}' "http://$origin/login.php") || return 1
        [[ $redirect == "308 https://$origin/login.php" ]] || return 1
        [[ $(fetch --cacert "$etc/site.crt" "https://$origin/version.txt") == "$version" ]] || return 1
    done
    fetch --cacert "$etc/site.crt" https://sample.test/login.php | grep -F '<form action="login.php"' >/dev/null
}
for attempt in 1 2 3 4 5; do
    if healthy; then
        trap - EXIT HUP INT TERM
        printf 'PASS HTTPS, redirects and login at version %s. Public copy %s/site.crt\n' "$version" "$etc"
        openssl x509 -in "$etc/site.crt" -noout -fingerprint -sha256 -enddate
        exit 0
    fi
    sleep 1
done
stop 'A redirect, certificate, version or login check failed.'
