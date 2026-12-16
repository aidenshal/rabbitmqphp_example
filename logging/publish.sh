#!/bin/bash
# Keep the other environments moving when one is unavailable.
status=0
for env in dev qa prod; do
    php /opt/applyweek/logging/snapshot.php "$env" || status=1
done
exit "$status"
