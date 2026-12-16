# Following an error across four machines

A failed registration creates a small record with a random event ID. The worker journals the ID and sends the event to the matching environment's applyweek.errors queue. A single writer on Server 3 validates it, appends the event to disk and acknowledges delivery. An earlier publisher without an ID gets one at the writer. A broker outage can still leave events only in the local journal.

Server 3 checks the file and publishes a complete snapshot every 45 seconds. A fanout exchange copies each snapshot to one queue per destination on the same vhost. A queue holds just the latest copy. A separate systemd timer on each other machine pulls its own copy every minute. No mirror consumes from the original error queue. Read permissions on the snapshot queues do not grant access to login requests. The machines communicate over Tailscale. This design uses the existing broker path because Tailscale SSH intercepts normal OpenSSH logins.

Files stay under /var/log/applyweek/{dev,qa,prod}/events.jsonl. Only the last complete, matching snapshot is installed. A file that shrinks, changes earlier records or exceeds 2 MB needs manual review. This limit suits a classroom demo. A failed mirror retried later can recover the entire history. Records are neither passwords nor application payloads.

## Setup and verification

Use the staging and host installers in [the operations guide](operations.md). Keep the private files under ~/.config/applyweek. Only the salted hashes go to the broker. The broker script imports the named mirror queues, accounts and permissions and leaves previous credentials alone. No queue is purged.

Run one duplicate registration in QA. On Server 3 print only the newest ID and compare digests on all four machines after two minutes. On the mirror hosts use sudo to read the log. A match in QA and no match in Dev or Production demonstrate environment separation.

```bash
tail -n 1 /var/log/applyweek/qa/events.jsonl | python3 -c 'import json,sys; print(json.load(sys.stdin)["event_id"])'
sudo sha256sum /var/log/applyweek/{dev,qa,prod}/events.jsonl
sudo grep -Fc -- 'PASTE_THE_EVENT_ID' /var/log/applyweek/{dev,qa,prod}/events.jsonl
```

The snapshot publisher and mirror timers are independent of the login path. To pause copying, stop the snapshot timer and mirror timers. Leave the original log writers running.

See [RabbitMQ queue permissions](https://www.rabbitmq.com/docs/access-control) for the difference between publishing an event and reading a queue.
