#!/usr/bin/env bash
# Fast offline checks from the repository root. No server passwords required.
set -euo pipefail
cd "$(dirname "$0")/.."
for file in sample/*.php login.php.inc planner.php.inc logging/events.php \
    datasource/*.php testRabbitMQServer.php get_host_info.inc rabbitMQLib.inc \
    tests/*.php tools/password_audit.php; do
    php -l "$file" >/dev/null
done
bash -n deploy/qa/install.sh
bash -n deploy/https/certificate.sh
php tests/planner.php
python3 -B tests/frontend_test.py
python3 -B tests/collector_test.py
python3 -B tests/logging_test.py
# Release tests intentionally produce failure records for rejected fixtures.
python3 -B tests/release_test.py >/dev/null
printf '%s\n' 'PASS offline checks'
