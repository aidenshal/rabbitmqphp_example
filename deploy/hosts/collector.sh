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
printf '[Service]\nWorkingDirectory=%s\nExecStart=\nExecStart=/usr/bin/php %s/datasource/collect_jobs.php %s\n' "$folder" "$folder" "$args" > "$dir/50-applyweek.conf"
systemctl daemon-reload
if [[ $1 != prod ]]; then
    if ! systemctl start "$unit.service"; then
        journalctl -u "$unit.service" -n 8 --no-pager
        exit 1
    fi
    journalctl -u "$unit.service" -n 10 -o cat --no-pager
fi
systemctl enable --now "$unit.timer"
systemctl list-timers --all --no-pager "$unit.timer"
