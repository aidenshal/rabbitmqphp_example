# Production worker for the private RabbitMQ cluster

Install `live_worker.php` alongside the reviewed backend files on the writer. It imports [the existing dispatcher](../../../testRabbitMQServer.php) without starting the original queue listener. The dispatcher receives a [loginDB](../../../login.php.inc) connected to the selected local MySQL socket. All the existing app rules still run in that class.

## Staging check

Use the service account and systemd credentials. Load `worker.json` with the `aw_worker` identity, password and worker keypair from [new-keys.php](../new-keys.php). Load `database.ini` with the existing writer's `user`, `password`, `database` and `socket`. Keep both files outside the source tree. The CLI requires an explicit mode.

- `/usr/bin/php /path/to/app/live_worker.php --observe` is for an isolated queue during setup. It requires writable primary 49002, then runs *only* `planner_ready` inside a read-only transaction. This checks the planner columns and reports whether any jobs are present. Other authorized calls receive an encrypted refusal. Stop this observer before moving real clients onto this queue.
- `/usr/bin/php /path/to/probe.php /etc/applyweek-ha/client` uses the installed [sealed client](../client/rabbitMQLib.inc) under the website's OS identity. It issues only `planner_ready`. It returns zero on a valid answer, including an empty dataset. It never requests a user record.
- `--active` requires a separately authorized writer. The root-owned regular file `/run/applyweek-ha/permit.json` must have mode 0644 and contain an integer writer ID, a positive integer epoch and an unexpired integer Unix timestamp in `expires`. The service pins its starting epoch and checks the permit before each poll and again before dispatch. This also covers reading jobs because that call can touch a session. The server ID, local account, binary logging, database and writable state are checked on the same connection that handles each request. Server 2 uses `aw_prod_app` on primary 49002. Server 3 can only take writes as `aw_s3_app` on 49003 after a separately approved role change.

Only a separate authority may issue the permit. Removing a permit prevents further dispatches, but cannot cancel an SQL transaction already underway. Fence the previous database writer, drain requests and verify replication before changing roles. The worker never changes database roles itself.

## Serving proof for the Server 4 gateway

The normal planner check stays available during staging. A second, stricter mode checks whether the worker can serve users. The gateway runs the following read-only command under the web account.

```bash
/usr/bin/php /etc/applyweek-ha/client/probe.php /srv/applyweek-standby/web/1.0.12 --serving
```

The web client sends a fresh random challenge in the encrypted planner request. The observer refuses that challenge. The active worker verifies the local writable database and its current permit, reads the planner in a read-only transaction, then verifies the same permit term again. It returns the challenge with the writer ID, epoch and permit expiry in the private reply. The probe compares the challenge and reports only the role and lifetime. An older worker's ordinary planner answer cannot pass this check.

The [gateway checker](../gateway/health.py) requires at least six seconds left on the permit. It records the root-approved writer ID and epoch in `/run/applyweek-gateway-term`. A refresh from a different writer or epoch requires a new operator decision. The checker shortens its readiness window to account for the Lua selector's 45-second limit and three-second cache. Keep both clocks synchronized. This check establishes current permission to serve. It does not execute a write, prove exclusive ownership across disconnected hosts or issue a permit.

On an already staged setup, keep local routing disabled. Update the root-owned gateway checker first. Then replace the Server 4 web probe and the Server 2 worker with the reviewed files, preserving ownership and permissions. The installers stop on differing files, so compare and back up those files before replacement. Only a new worker process loads the new PHP code. During staging, restart only the isolated observer after confirming the active cluster worker is inactive. The existing Production worker runs separately. A regular planner check should still succeed while the stricter check must fail on an observer. The other staged clients may use the same updated probe for consistent version checks.

## Request handling

The worker polls `applyweek.requests` using manual acknowledgements. This permits an idle worker to detect permit expiry. The RabbitMQ consumer count can therefore be zero. Look for a successful planner probe to demonstrate processing. No queue declaration or binding runs here.

RabbitMQ checks the AMQP user ID supplied by the sender. The worker requires the expected user, route, request type, short validity window, correlation ID, authenticated ciphertext integrity and matching encrypted reply queue. An `aw_collector` identity can import jobs or check readiness. An `aw_web` identity can run website operations or check readiness. The sealed box keeps application data private. Peer identity comes from broker authentication and restricted broker accounts.

The worker encrypts the result for the client's temporary key and publishes to its private queue. It waits for [publisher confirmation](https://www.rabbitmq.com/docs/confirms), checks for a mandatory return, then acknowledges the original delivery. This uses [the PHP AMQP channel API](https://github.com/php-amqp/php-amqp/blob/latest/stubs/AMQPChannel.php). Stale messages, broker redeliveries and ambiguous outcomes are rejected without requeue. This favors avoiding duplicate writes. A lost response can leave a completed change with an unknown outcome. Inspect application state before trying again. This does not provide exactly-once handling for separate new submissions.

Run `php -n deploy/standby/worker/test_worker.php` from the repository root with sodium enabled and the AMQP extension disabled. It exercises the actual sealed client, probe and worker with in-memory AMQP objects, invented keys and a mock dispatcher. Run `python3 -IB deploy/standby/worker/test_serving.py` to check the gateway proof format and time limits. No accounts, databases or running services are involved.
