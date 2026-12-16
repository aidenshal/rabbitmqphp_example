#!/bin/bash
# Install the new collectors without replacing the service user's Git checkout.
set -euo pipefail
cd "$(dirname "$0")/../.."
[[ $EUID == 0 && $(hostname -s) == it490server4 && ${SUDO_USER:-} == aiden ]]
case ${1:-} in
    dev|qa) unit=applyweek-collector@$1; args=--$1 ;;
    prod) unit=applyweek-collector; args=--prod ;;
    *) echo 'Use dev, qa or prod'; exit 2 ;;
esac
if systemctl is-active --quiet "$unit.service"; then echo 'Import in progress'; exit 1; fi
old=/home/aiden/git/rabbitmqphp_example
install -d -m 0755 /opt/applyweek
folder=$(mktemp -d "/opt/applyweek/collector-$1.XXXXXXXX")
chgrp aiden "$folder"
chmod 0750 "$folder"
for file in datasource/{collect_jobs,collector_config}.php logging/events.php get_host_info.inc path.inc rabbitMQLib.inc; do
    php -l "$file" >/dev/null
    install -D -g aiden -m 0640 "$file" "$folder/$file"
done
ln -s "$old/host.ini" "$folder/host.ini"
if [[ $1 == prod ]]; then ln -s "$old/testRabbitMQ.ini" "$folder/testRabbitMQ.ini"; fi
runuser -u aiden -- php -r 'require $argv[1]."/datasource/collector_config.php";
    [$env,$config]=collectorOptions([$argv[2]], $argv[1], "/home/aiden");
    echo "Verified local settings for $env\n";' "$folder" "$args"
if [[ $1 != prod ]]; then
    install -m 0644 systemd/applyweek-collector@.service "systemd/$unit.timer" /etc/systemd/system/
fi
dir=/etc/systemd/system/$unit.service.d
install -d -m 0755 "$dir"
if [[ -f $dir/50-applyweek.conf ]]; then cp "$dir/50-applyweek.conf" "$folder/previous.conf"; fi
# If the new import fails, put the previous schedule back. Never delete jobs.
restore() {
    trap - ERR
    if [[ -f "$folder/previous.conf" ]]; then
        cp "$folder/previous.conf" "$dir/50-applyweek.conf"
    else
        mv "$dir/50-applyweek.conf" "$dir/50-applyweek.disabled"
    fi
    systemctl daemon-reload
    echo "Collector change stopped for $1. Previous service settings restored." >&2
    exit 1
}
printf '[Service]\nWorkingDirectory=%s\nExecStart=\nExecStart=/usr/bin/php %s/datasource/collect_jobs.php %s\n' "$folder" "$folder" "$args" > "$dir/50-applyweek.conf"
trap 'restore "$1"' ERR
systemctl daemon-reload
# A timer can be enabled even when the importer cannot reach the worker.
start=$(date +%s)
systemctl start "$unit.service"
systemctl show "$unit.service" -p Result --value | grep -Fx success
journalctl -u "$unit.service" --since "@$start" -o cat --no-pager |
    grep -E '^Saved/updated [1-9][0-9]* postings\.$'
systemctl enable --now "$unit.timer"
trap - ERR
systemctl list-timers --all --no-pager "$unit.timer"
