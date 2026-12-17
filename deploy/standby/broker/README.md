# Production queue standby

Servers 1, 3 and 4 each run one broker on a different physical computer. Server 2 shares the Mac with Server 1, so it runs the worker without a second broker vote. A [quorum queue](https://www.rabbitmq.com/docs/quorum-queues) keeps one copy per broker. Two of the three copies form a majority. The setup checks used all three machines and left customer traffic on the original `testhost/testQueue` route.

## What the operator can show

On an enrolled node, run this read-only command in a private Terminal. Keep the sudo prompt off screen.

```bash
sudo /usr/bin/python3 -IB /etc/applyweek-mq/cluster.py status
```

The installation check confirmed `members: 3`, three online copies and a leader for both `applyweek.requests` and `applyweek.errors`, and `permissions_checked: true`. This check flags any missing member even if two copies can still form a majority.

**Why can consumers be zero?** RabbitMQ counts subscribed consumers. The [Server 2 observer](../worker/live_worker.php) asks for one message at a time with `get()` and waits a quarter of a second when the queue is empty. It never subscribes. Check its service on Server 2, then show the corresponding reply on Server 4.

```bash
# Server 2
systemctl is-active applyweek-backend applyweek-quorum-observe

# Server 4
systemctl is-active applyweek-standby-planner.timer
journalctl -b -u applyweek-standby-planner.service -n 12 --no-pager -o cat | grep 'PASS planner_ready'
```

The [timer](../web/applyweek-standby-planner.timer) runs roughly every two minutes. A fresh PASS shows that the private site's PHP client sent a request, the observer read the Production primary, and the client verified its encrypted reply. No login or import occurs. The current observer accepts only this readiness operation.

On Server 3, the timer checks cluster and queue membership about every 90 seconds. Its output shows `permissions_checked: false` because the full permission review runs only in the manual status command.

```bash
systemctl is-active applyweek-mq applyweek-mq-epmd applyweek-mq-check.timer
journalctl -b -u applyweek-mq-check.service -o cat -n 20 --no-pager | grep '"members"'
journalctl -u applyweek-standby-logs-check.service -o cat -n 8 --no-pager | grep 'PASS aw_logs'
```

The last command shows the [one-time passive inspection](../logs/README.md) if the journal still retains it. It verified that the reader account could inspect the error queue. It read no message. The optional consumer remains disabled and existing Production logging continues separately.

## How the parts fit together

- [The installer](cluster.py) starts a separate broker and a private Erlang node mapper as `applyweek-mq`. A separate service home, cookie, data directory, log directory, node names and ports keep the existing RabbitMQ services and their virtual hosts in place. No web management plugin is enabled.
- Application clients reach port 5678 on a Tailscale address. The private mapper uses 14369 and the brokers communicate on 25678. The configuration uses [static peer discovery](https://www.rabbitmq.com/docs/cluster-formation) and a process-specific host map. The script leaves the machine's hosts file alone.
- The cluster contains one Production virtual host, `applyweek_live`. The topic exchange `applyweek.topic` sends routing key `jobs` to the durable queue `applyweek.requests`. The broker creates an exclusive, temporary reply queue per request. The `aw_logs` role can only read the separate `applyweek.errors` queue.
- The observer waits for the broker to confirm its reply before acknowledging a successful request. A client that disconnects can lose its temporary queue. The [client](../client/rabbitMQLib.inc) avoids automatically repeating a request once publication starts. See [RabbitMQ reliability](https://www.rabbitmq.com/docs/reliability).

## Provisioning reference

Install the reviewed runtime from [runtime.py](../runtime.py) first. Use a private, operator-owned input file containing the same high-entropy Erlang cookie on all three hosts. Keep the cookie, RabbitMQ data, account hashes and configuration files outside Git. Never display them in recordings.

1. From the reviewed staging directory run `sudo /usr/bin/python3 -IB deploy/standby/broker/cluster.py install "$COOKIE_FILE"` on Server 3 first. Check its result, then install Server 1 and Server 4 one at a time. The file path must be absolute. Existing nodes never need a reset to run a health check.
2. Once three members are online, provision on Server 3 with `sudo /usr/bin/python3 -IB /etc/applyweek-mq/cluster.py configure "$HASH_FILE"`. This private file holds only the salted RabbitMQ hashes for `aw_web`, `aw_worker`, `aw_collector` and `aw_logs`. Use the prepared credentials for each role. Avoid giving clients the Erlang cookie.
3. Confirm both queues, the binding, permissions and timer. Keep existing traffic on its approved route until the separate application checks pass. A failed verification is a reason to inspect the named service, connectivity and peer identity. Do not erase node data, force a quorum or skip pending requests.

For an offline check with invented settings, run `python3 -IB deploy/standby/broker/cluster_test.py` from the project root.
