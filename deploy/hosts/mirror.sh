#!/bin/bash
# A restricted system user can read only its own queues.
set -euo pipefail
cd "$(dirname "$0")/../.."
[[ $EUID == 0 ]]
case $(hostname -s) in
    it490server|it490server2) owner=aiden_shal ;;
    it490server4) owner=aiden ;;
    *) echo 'Do not install a mirror on the broker.' >&2; exit 1 ;;
esac
[[ ${SUDO_USER:-} == "$owner" ]]
if ! id applyweek-logs >/dev/null 2>&1; then
    useradd --system --no-create-home --user-group --shell /usr/sbin/nologin applyweek-logs
fi
install -d -m 0755 /etc/applyweek /opt/applyweek/logging
secret=/home/$owner/.config/applyweek/snapshot.password
[[ -f "$secret" && ! -L "$secret" && $(stat -c %U "$secret") == "$owner" ]]
install -m 0640 -o root -g applyweek-logs "$secret" /etc/applyweek/snapshot.password
install -m 0644 logging/{snapshot.php,mirror.py} /opt/applyweek/logging/
install -m 0644 systemd/applyweek-mirror@.* /etc/systemd/system/
systemctl daemon-reload
for env in dev qa prod; do
    systemctl enable --now "applyweek-mirror@$env.timer"
    systemctl start "applyweek-mirror@$env.service"
    wc -l /var/log/applyweek/"$env"/events.jsonl
    sha256sum /var/log/applyweek/"$env"/events.jsonl
done
