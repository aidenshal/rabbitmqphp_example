# Matching events on four machines

Guide 2 at 05:47 allows file synchronization. Each vhost retains its own applyweek.errors queue. Server 3 runs one log writer per vhost. The web, worker and collector nodes pull a separate copy per environment. A mirror replaces a complete file after checking every environment label and confirming that the previous file is an exact prefix. A truncated or rotated source needs manual review. This simple approach is for small course logs.

The backend records duplicate registration, failed database operations and an unavailable backend. The collector records failures after the target is known, including API and broker failures. Preview and missing or ambiguous configurations stay local. The local journal gets the same event ID before publishing. A failed publish can leave a local-only event. There is no promise of automatic replay or exactly-once delivery.

## After review

1. Install logging/events.php in the same relative directory as the worker and collector code. Retire the old per-environment login-hook patch for this version. The same worker selects the environment from its own testRabbitMQ.ini. Verify access to the error queue for each publisher.
2. On Server 3 keep all three private reader password files, existing vhosts, queues and service users. Install writer.py and the three matching entry points together. Restart one writer at a time and verify it is active. Do not add a second reader to the same queue.
3. On Servers 1, 2 and 4 use an unprivileged applyweek-logs account with its own home. Install logging/mirror.py as /opt/applyweek/logging/mirror.py. Give each host and environment a distinct SSH key. Configure aliases applyweek-logs-dev, applyweek-logs-qa and applyweek-logs-prod in that account's SSH config with verified host keys, IdentitiesOnly yes, and the matching key. Server 3 must restrict each public key to the matching file. Example authorized_keys prefix for the QA key on the reader account follows.

       restrict,command="/usr/bin/cat /var/log/applyweek/qa/events.jsonl"

4. Install the mirror service and timer templates on Servers 1, 2 and 4 only. Check each source with the matching service user first. Then reload systemd and enable the three timer instances applyweek-mirror@dev.timer, applyweek-mirror@qa.timer and applyweek-mirror@prod.timer. Never point a mirror at the central writer's own directory.
5. Trigger a duplicate with a QA test account. On the broker, print only the ID using the first command. After a minute run the second command on all four machines with that ID. Expect a QA match and no Dev or Prod match.

```bash
tail -n 1 /var/log/applyweek/qa/events.jsonl | python3 -c 'import json,sys; print(json.load(sys.stdin)["event_id"])'
grep -Fc -- 'REPLACE_WITH_EVENT_ID' /var/log/applyweek/{dev,qa,prod}/events.jsonl
```

Run python3 -B tests/logging_test.py offline to check ID preservation, wrong environments and incomplete copies. It uses a stand-in exchange and local test folders.
