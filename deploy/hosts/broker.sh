#!/bin/bash
# Install on Server 3. No changes to the existing worker or logreader accounts.
set -euo pipefail
cd "$(dirname "$0")/../.."
[[ $EUID == 0 && $(hostname -s) == it490server3 && ${SUDO_USER:-} == aidens ]]
# Verify both readers before asking RabbitMQ to import any definitions.
php -r 'exit(class_exists("AMQPConnection") ? 0 : 1);'
/usr/bin/python3 -IB -c 'import pika'
for env in dev qa prod; do
    runuser -u aidens -- test -r "/home/aidens/.config/applyweek/$env-logreader.password"
done
install -d -m 0755 /etc/applyweek /opt/applyweek/logging
python3 -B deploy/hosts/broker.py /home/aidens/.config/applyweek/incoming
php -l logging/snapshot.php
install -m 0644 logging/{snapshot.php,publish.sh,writer.py,*_log_writer.py} /opt/applyweek/logging/
install -m 0644 systemd/applyweek-snapshots.* /etc/systemd/system/
# Override the entry point instead of replacing any locally edited Python files.
for env in dev qa prod; do
    unit=applyweek-$env-logwriter.service
    dir=/etc/systemd/system/$unit.d
    # Verify both readers before asking RabbitMQ to import any definitions.
php -r 'exit(class_exists("AMQPConnection") ? 0 : 1);'
/usr/bin/python3 -IB -c 'import pika'
for env in dev qa prod; do
    runuser -u aidens -- test -r "/home/aidens/.config/applyweek/$env-logreader.password"
done
install -d -m 0755 "$dir"
    printf '[Service]\nExecStart=\nExecStart=/usr/bin/python3 -B /opt/applyweek/logging/%s_log_writer.py\n' "$env" > "$dir/50-applyweek.conf"
    systemctl daemon-reload
    systemctl restart "$unit"
    sleep 3
    if ! systemctl is-active --quiet "$unit"; then
        mv "$dir/50-applyweek.conf" "$dir/50-applyweek.disabled"
        systemctl daemon-reload
        systemctl restart "$unit"
        echo "Restored old $env writer. Review journal." >&2
        exit 1
    fi
    echo "Active $env log writer"
done
systemctl enable --now applyweek-snapshots.timer
systemctl start applyweek-snapshots.service
journalctl -u applyweek-snapshots.service -n 6 --no-pager -o cat
echo 'PASS Server 3 writers and snapshot delivery'
