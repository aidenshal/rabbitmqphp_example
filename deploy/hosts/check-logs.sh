#!/bin/bash
# sudo bash deploy/hosts/check-logs.sh [Unix second before the Dev and QA tests]
# Compare the single JSON line from each machine. Never print event data.
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
fail() { printf '{"error":"%s"}\n' "$1"; exit 1; }
[[ $EUID == 0 ]] || fail 'Run with sudo'
[[ $# -le 1 && ${1-0} =~ ^[0-9]{1,12}$ ]] || fail 'Expected an optional Unix timestamp'

active() {
    systemctl is-active --quiet "$1" 2>/dev/null || fail "Inactive $1"
}
scheduled() {
    active "$1.timer"
    # Successful oneshots normally sit inactive between timer runs.
    [[ $(systemctl show "$1.service" -p Result --value 2>/dev/null) == success ]] ||
        fail "Check $1.service"
}
case $(hostname -s) in
    it490server3)
        role=source
        scheduled applyweek-snapshots
        for env in dev qa prod; do active "applyweek-$env-logwriter.service"; done ;;
    it490server|it490server2|it490server4)
        role=mirror
        for env in dev qa prod; do scheduled "applyweek-mirror@$env"; done ;;
    *) fail 'Unknown ApplyWeek host' ;;
esac

exec /usr/bin/python3 -IB - "$role" "${1-0}" <<'PY'
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time

root = Path('/var/log/applyweek')
since = int(sys.argv[2])
manifest = {}
ids = {}


def fail(message):
    print(json.dumps({'error': message}, separators=(',', ':')))
    sys.exit(1)


def timestamp(value):
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError
    return stamp.timestamp()


def unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError
    return fields


def check_event(line, env):
    record = json.loads(line.decode('utf-8'), object_pairs_hook=unique_fields)
    if not isinstance(record, dict) or record['environment'] != env:
        raise ValueError
    received = timestamp(record['received_at'])
    event = record['event']
    if not re.fullmatch('[a-z_]{3,60}', event):
        raise ValueError
    # Older entries have no ID. The writer drops bad payloads and logs a short marker.
    fields = {'environment', 'event', 'received_at'}
    if event != 'invalid_log_message':
        fields.update(['source_host', 'timestamp'])
        timestamp(record['timestamp'])
        if not re.fullmatch('[A-Za-z0-9_.-]{1,128}', record['source_host']):
            raise ValueError
    if 'event_id' in record:
        fields.add('event_id')
        key = record['event_id']
        if not re.fullmatch('[a-f0-9]{32}', key) or ids.setdefault(key, env) != env:
            raise ValueError
    if fields != record.keys():
        raise ValueError
    return 'event_id' in record and event == 'registration_duplicate' and received >= since


for env in ('dev', 'qa', 'prod'):
    path = root / env / 'events.jsonl'
    try:
        if root.is_symlink() or path.parent.is_symlink() or path.is_symlink() or not path.is_file():
            fail(env + ' expected a regular log file')
        with path.open('rb') as stream:
            if sys.argv[1] == 'mirror' and time.time() - os.fstat(stream.fileno()).st_mtime >= 180:
                fail(env + ' stale mirror')
            data = stream.read(2000001)
        if len(data) > 2000000 or (data and not data.endswith(b'\n')):
            fail(env + ' oversized or incomplete log')
        found = False
        for line in data.splitlines():
            if check_event(line, env):
                found = True
        if env != 'prod' and not found:
            fail(env + ' missing new registration_duplicate evidence')
        manifest[env] = hashlib.sha256(data).hexdigest()
    except OSError:
        fail(env + ' could not read log')
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
        fail(env + ' invalid event or mixed environments')

print(json.dumps(manifest, separators=(',', ':')))
PY
