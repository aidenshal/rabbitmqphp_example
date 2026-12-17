# Production queue standby

ApplyWeek has three physical computers. Servers 1 and 2 are VMs on the same Mac, so only Server 1 has a broker vote. Server 3 and Server 4 each get one vote. Each Production request and error queue has its own leader and two followers. A majority of two elects a leader and confirms a change. Losing two members prevents a majority. Read the [RabbitMQ quorum queue guide](https://www.rabbitmq.com/docs/quorum-queues) for the limits on availability and delivery.

## What the operator can show

On an enrolled node, run this read-only command in a private Terminal. Keep the sudo prompt off screen.

```bash
sudo /usr/bin/python3 -IB /etc/applyweek-mq/cluster.py status
```

Look for three cluster members, three online copies for each queue, one leader per queue, and `permissions_checked` set to true. The consumer counts reflect the clients actually connected. A queue with no consumers has no active handler. The check requires *all three* members for a complete installation result. A two-member majority may still serve traffic but this command will flag degraded redundancy.

On Server 3, the check timer verifies cluster and queue membership about every 90 seconds. The periodic check skips the more expensive role and permission checks.

```bash
systemctl is-active applyweek-mq applyweek-mq-epmd applyweek-mq-check.timer
journalctl -b -u applyweek-mq-check.service -o cat -n 20 --no-pager | grep '"members"'
```

Explain that successful membership checks demonstrate replication of the queues. A separate read request and matching reply are needed to prove that a PHP worker answers through the new route. Queue health on its own cannot establish that the website has switched to these brokers or that a real outage has been tested.

## How the parts fit together

- [The installer](cluster.py) starts a separate broker and a private Erlang node mapper as `applyweek-mq`. A separate service home, cookie, data directory, log directory, node names and ports keep the existing RabbitMQ services and their virtual hosts in place. No web management plugin is enabled.
- Application clients reach port 5678 on a Tailscale address. The private mapper uses 14369 and the brokers communicate on 25678. The configuration uses [static peer discovery](https://www.rabbitmq.com/docs/cluster-formation) and a process-specific host map. The script leaves the machine's hosts file alone.
- The cluster contains one Production virtual host, `applyweek_live`. The topic exchange `applyweek.topic` sends routing key `jobs` to the durable queue `applyweek.requests`. The broker creates an exclusive, temporary reply queue per request. The `aw_logs` role can only read the separate `applyweek.errors` queue.
- The application must wait for publisher confirmations and acknowledge a request after the work succeeds. Duplicate requests need a stable request ID and safe handling by the worker. An exclusive reply queue can disappear if its client disconnects. Never assume a missing reply proves a write failed. See [RabbitMQ reliability](https://www.rabbitmq.com/docs/reliability).

## Provisioning reference

Install the reviewed runtime from [runtime.py](../runtime.py) first. Use a private, operator-owned input file containing the same high-entropy Erlang cookie on all three hosts. Keep the cookie, RabbitMQ data, account hashes and configuration files outside Git. Never display them in recordings.

1. From the reviewed staging directory run `sudo /usr/bin/python3 -IB deploy/standby/broker/cluster.py install "$COOKIE_FILE"` on Server 3 first. Check its result, then install Server 1 and Server 4 one at a time. The file path must be absolute. Existing nodes never need a reset to run a health check.
2. Once three members are online, provision on Server 3 with `sudo /usr/bin/python3 -IB /etc/applyweek-mq/cluster.py configure "$HASH_FILE"`. This private file holds only the salted RabbitMQ hashes for `aw_web`, `aw_worker`, `aw_collector` and `aw_logs`. Use the prepared credentials for each role. Avoid giving clients the Erlang cookie.
3. Confirm both queues, the binding, permissions and timer. Keep existing traffic on its approved route until the separate application checks pass. A failed verification is a reason to inspect the named service, connectivity and peer identity. Do not erase node data, force a quorum or skip pending requests.

For an offline check with invented settings, run `python3 -IB deploy/standby/broker/cluster_test.py` from the project root.
