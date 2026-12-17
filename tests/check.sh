#!/usr/bin/env bash
# Fast offline checks from the repository root. No server passwords required.
set -euo pipefail
cd "$(dirname "$0")/.."
for file in sample/*.php login.php.inc planner.php.inc logging/*.php \
    datasource/*.php testRabbitMQServer.php get_host_info.inc rabbitMQLib.inc \
    tests/*.php tools/*.php deploy/replica/*.php ha/replica_student.php; do
    php -l "$file" >/dev/null
done
for script in deploy/*.sh deploy/*/*.sh logging/*.sh; do
    bash -n "$script"
done
python3 -IB tests/role_check_test.py
python3 -IB tests/db_install.py
php tests/replica_export_test.php
python3 -IB tests/seed_vault_test.py
python3 -IB deploy/continuous/primary_test.py
python3 -IB deploy/continuous/receiver_test.py
python3 -B tests/live_smoke_test.py
python3 -B tests/finish_test.py
python3 -B tests/snapshot_test.py
python3 -IB tests/check_logs_test.py
python3 -IB tests/writers_test.py
python3 -B tests/console_test.py
php tests/planner.php
python3 -B tests/frontend_test.py
python3 -B tests/collector_test.py
python3 -B tests/logging_test.py
# Release tests intentionally produce failure records for rejected fixtures.
python3 -B tests/release_test.py >/dev/null
printf '%s\n' 'PASS offline checks'
