# Optional Production queue evidence on Server 3

The separate broker uses the virtual host `applyweek_live`. Its `applyweek.errors` queue
holds Production error events. A virtual host acts as a separate set of queues.
The existing reader for `testhost` and the Dev and QA readers keep their own routes.
This directory provides a receiver only. It changes no publishers or forwarding.

## Stage without consuming

Use the Server 3 operator account and the existing system Python with Pika.
Stage the reviewed contents of this directory together and transfer only
`aw_logs.json` from the private credential set. Keep it outside the repository,
owned by the operator or root with mode 0600. Set `AW_LOGS_FILE` to its absolute path.

```bash
sudo /usr/bin/python3 -IB deploy/standby/logs/install.py "${AW_LOGS_FILE:?}"
sudo systemctl start applyweek-standby-logs-check.service
sudo journalctl -u applyweek-standby-logs-check.service -n 5 --no-pager -o cat
```

[The installer](install.py) writes a root-only credential and a reader under
`/etc/applyweek-standby-logs`, installs two systemd units and reloads the unit catalog.
It neither enables nor starts the reader. Each unit gets its own short-lived
credential copy through `LoadCredential`. No broker administrator access is involved.

[The one-shot check](applyweek-standby-logs-check.service) connects to Server 3's
own Tailscale IP on port 5678 and uses a **passive** queue declaration. This asks
RabbitMQ for two counts. The `aw_logs` account has read permission on this queue,
which is sufficient for [passive declarations on RabbitMQ 4.2.9](https://www.rabbitmq.com/docs/4.2/access-control).
It never reads or acknowledges a message. A PASS establishes access to the existing
queue. It cannot prove that a publisher delivers events or that a file was written.

## Optional reader

Leave [the reader service](applyweek-standby-logs.service) disabled during staging.
An operator can explicitly enable it after reviewing the Production event path
and confirming that the new queue has no other reader. Avoid forwarding the same
event to two paths.

```bash
sudo systemctl enable --now applyweek-standby-logs.service
systemctl is-active applyweek-standby-logs.service
```

[The consumer](reader.py) asks for one event at a time. It retains only approved
event names and metadata, marking invalid input as `invalid_log_message`. It
flushes each JSON line to disk before acknowledging receipt. If the same event
is delivered again, its event ID can identify it. The local journal lives at
`/var/log/applyweek-standby-logs/events.jsonl` and is separate from the existing
log files. Review disk usage and archive it privately as it grows.

To return to staged mode, use `sudo systemctl disable --now applyweek-standby-logs.service`.
This leaves existing evidence and the queue intact.

## Offline class example

Run `python3 -IB deploy/standby/logs/test_reader.py` from the repository root.
The three tests use a mock channel and an invented event. They verify that
the check only inspects the queue, consumption requires an explicit mode, and
the saved line is present when the acknowledgement is sent.

## Diagnosing a status timeout

The Ubuntu Pika library creates an internal pair of IPv4 sockets on loopback.
A policy permitting just the broker address let the direct operator check succeed
while the systemd check timed out. Both dedicated units allow exactly the broker
address and 127.0.0.1. The installer recognizes the earlier versions of these
two units and refuses unrelated replacements. Production firewall rules stay
unchanged. The repeated check succeeded with zero ready messages and zero
consumers on the new error queue. The original Production event route is separate.
