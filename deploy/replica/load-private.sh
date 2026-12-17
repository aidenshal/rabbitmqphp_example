#!/bin/bash
# Runs as the unprivileged operator in an empty directory on the unlocked volume.
set -euo pipefail
umask 077
ulimit -c 0
export PATH=/usr/bin:/bin
[[ $EUID != 0 && $(hostname -s) == it490server3 && $# == 2 ]]
here=$(cd "$(dirname "$0")" && pwd)
base="$HOME/.cache/applyweek-mysql84/root/usr"
export LD_LIBRARY_PATH="$base/lib/x86_64-linux-gnu"
export MYSQL_CLIENT="$base/bin/mysql" MYSQL_TEST_LOGIN_FILE=/nonexistent MYSQL_HISTFILE=/dev/null
unset MYSQL_PWD MYSQL_HOME
[[ -x "$MYSQL_CLIENT" && -x "$base/sbin/mysqld" && ! -e data && ! -e admin.cnf ]]
mkdir -m 700 data tmp
export TMPDIR="$PWD/tmp"
server=("$base/sbin/mysqld" --no-defaults --basedir="$base" --datadir="$PWD/data"
    --lc-messages-dir="$base/share/mysql-8.4" --plugin-dir="$base/lib/mysql/plugin"
    --tmpdir="$PWD/tmp" --socket="$PWD/db.sock" --pid-file="$PWD/private.pid"
    --server-id=49003 --skip-networking --mysqlx=OFF --secure-file-priv=NULL
    --event-scheduler=OFF --skip-log-bin --skip-replica-start --local-infile=OFF
    --innodb-buffer-pool-size=64M --innodb-redo-log-capacity=32M
    --innodb-log-buffer-size=8M --max-connections=8 --table-open-cache=64
    --performance-schema=OFF --log-error="$PWD/mysql.log")
echo 'Preparing the new socket-only MySQL instance.'
"${server[@]}" --initialize-insecure
# These files are private to the encrypted volume. No password is a process argument.
php -r '
    $pw = bin2hex(random_bytes(32));
    file_put_contents("admin.cnf", "[client]\nuser=root\npassword=".$pw."\n");
    file_put_contents("bootstrap.sql", "ALTER USER \x27root\x27@\x27localhost\x27 IDENTIFIED BY \x27".$pw."\x27;\n");
'
"${server[@]}" --init-file="$PWD/bootstrap.sql" &
child=$!
finish_seed() {
    # Only the private process created above. Never control another MySQL service.
    if kill -0 "$child" 2>/dev/null; then
        kill -TERM "$child"
        wait "$child"
    fi
}
trap finish_seed EXIT
mysql_ready() {
    "$MYSQL_CLIENT" --defaults-file="$PWD/admin.cnf" --protocol=socket --socket="$PWD/db.sock" \
        --connect-timeout=2 -N -e 'SELECT 1' >/dev/null 2>&1
}
for i in $(seq 1 120); do
    if mysql_ready; then break; fi
    kill -0 "$child" || exit 1
    sleep 0.5
done
mysql_ready || { echo 'Private socket unavailable.'; exit 1; }
unlink bootstrap.sql
php -d memory_limit=384M -d display_errors=0 -d log_errors=0 "$here/receive.php" load "$1" "$2"
trap - EXIT
finish_seed
echo 'PASS private MySQL shut down cleanly.'
