#!/bin/bash
# Keep credentials in place. Deploy a fresh worker and point only this unit at it.
set -euo pipefail
cd "$(dirname "$0")/../.."
[[ $EUID == 0 && $(hostname -s) == it490server2 && ${SUDO_USER:-} == aiden_shal ]]
target=${1:?Supply dev, qa or prod}
case "$target" in
    dev|qa) unit=applyweek-backend-$target.service; original=/home/aiden_shal/applyweek-$target-backend; vhost=applyweek_$target ;;
    prod) unit=applyweek-backend.service; original=/home/aiden_shal/git/applyweek-integration; vhost=testhost ;;
    *) exit 2 ;;
esac
exec 8>/run/lock/applyweek-worker.lock
flock -n 8
drop=/etc/systemd/system/$unit.d
conf=$drop/50-applyweek.conf
install -d -m 0755 "$drop"
if [[ ${2:-} == --restore-original ]]; then
    [[ -f "$conf" ]]
    mv "$conf" "$drop/50-applyweek.disabled"
    systemctl daemon-reload
    systemctl restart "$unit"
    systemctl is-active "$unit"
    exit
fi
[[ $# == 1 ]]
systemctl is-active --quiet "$unit"
runuser -u aiden_shal -- php -r '
    $mq=parse_ini_file($argv[1],true)["testServer"];
    exit($mq["VHOST"]===$argv[2] && $mq["QUEUE"]==="testQueue" ? 0 : 1);
' "$original/testRabbitMQ.ini" "$vhost"
install -d -m 0755 /opt/applyweek
install -d -m 0750 -g aiden_shal /opt/applyweek/workers
folder=$(mktemp -d "/opt/applyweek/workers/$target.XXXXXXXX")
chgrp aiden_shal "$folder"
chmod 0750 "$folder"
for file in path.inc get_host_info.inc rabbitMQLib.inc login.php.inc planner.php.inc logging/events.php testRabbitMQServer.php; do
    php -l "$file" >/dev/null
    install -D -m 0640 -g aiden_shal "$file" "$folder/$file"
done
for file in host.ini testRabbitMQ.ini config; do
    [[ -e "$original/$file" ]]
    ln -s "$original/$file" "$folder/$file"
done
bash deploy/db/install.sh "$target"
if [[ -f "$conf" ]]; then cp -p "$conf" "$folder/previous.conf"; fi
printf '[Service]\nWorkingDirectory=%s\nExecStart=\nExecStart=/usr/bin/php %s/testRabbitMQServer.php\nRestart=always\nRestartSec=5\n' "$folder" "$folder" > "$conf"
restore() {
    trap - ERR
    if [[ -f "$folder/previous.conf" ]]; then
        cp "$folder/previous.conf" "$conf"
    else
        mv "$conf" "$drop/50-applyweek.disabled"
    fi
    systemctl daemon-reload
    systemctl restart "$unit"
    echo "Restored the previous $target worker. Schema and backups retained." >&2
    exit 1
}
trap restore ERR
systemctl daemon-reload
systemctl restart "$unit"
sleep 4
systemctl is-active --quiet "$unit"
pid=$(systemctl show -p MainPID --value "$unit")
test "$(readlink -e "/proc/$pid/cwd")" = "$folder"
ss -Htnp state established '( dport = :5672 )' | grep -F "pid=$pid," >/dev/null
trap - ERR
printf 'PASS %s worker connected to RabbitMQ. Previous worker files preserved.\n' "$target"
