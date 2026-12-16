#!/bin/bash
# Use the same filesystem permissions, library and private settings as Apache.
set -euo pipefail
[[ $EUID == 0 && $(hostname -s) == it490server && ${1:-} =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]
base=/srv/applyweek/prod/published
site=$base/releases/$1
[[ $(readlink -e "$site") == "$site" ]]
[[ $(readlink -e "$site/testRabbitMQ.ini") == /var/www/testRabbitMQ.ini ]]
probe=$(realpath "$(dirname "$0")/../../tools/readiness.php")
cd "$site"
runuser -u www-data -- test -r sample/plan.php
# Require a positive reply. A legacy PHP client could exit with status 0 on error.
result=$(runuser -u www-data -- php -d display_errors=0 -- prod < "$probe")
[[ $result == 'PASS prod planner worker, schema and job import' ]]
echo "$result"
