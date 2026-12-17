# Server 3 standby worker

The Production worker on Server 2 still handles requests. Server 3 keeps the same dispatcher loaded in PHP and checks the local replica every ten seconds. It runs the existing `planner_ready` request, checks tables and verifies that jobs are available. This service cannot connect to RabbitMQ and never reads a user's password or session token.

## Routine checks

Run these on Server 3. They show the worker's local result and a separate check of the replication stream.

```bash
systemctl is-active applyweek-receiver applyweek-receiver-check.timer applyweek-standby-worker
cat /run/applyweek-standby-worker/ready.json
sudo /usr/bin/python3 -IB /etc/applyweek-receiver/standby.py status
```

Look for a recent timestamp, `ok` true and `consuming` false. The status command also checks that the encrypted volume is mounted, the source matches, both replication threads are running, the receiver caught up, and the new local writer remains locked. After a reboot, [unlock the receiver](../../../docs/production-replica.md#recovery-after-a-restart). The standby unit follows the receiver service.

## One-time preparation

The receiver must already be healthy. The installer expects PHP CLI with mysqli and AMQP and the reviewed receiver helper. Run from a verified staged copy of the project on Server 3 as the regular operator. The operator must schedule a brief receiver maintenance interval. The primary keeps accepting requests, so the replica may temporarily fall behind.

```bash
sudo /usr/bin/python3 -IB deploy/standby/database/install.py prepare
```

1. [install.py](install.py) checks the source and applied position. It saves the receiver configuration and stops the normal receiver and its timer for a clean restart.
2. A temporary MySQL process uses the encrypted data directory with a private socket, no incoming network access, replication threads disabled, and ordinary read-only mode on. MySQL requires a short exception to the stronger read-only setting for the local administrator to create service accounts. The live receiver keeps its strong restriction. Only SQL service grants change. No application rows are updated.
3. The private process shuts down. The receiver resumes continuous replication with binary logging enabled. The check waits for the earlier position and then confirms it caught up. The installer restores the original configuration if this stage fails.
4. [The worker service](applyweek-standby-worker.service) grants a separate service identity access to the local socket and one read credential. [worker.php](worker.php) loads the real dispatcher, begins a read-only transaction and checks the schema and job availability. It publishes only a small local health record. The separate future writer credential remains root-only inside the encrypted volume. The service account for writes has an account lock.

A passing check demonstrates a running dispatcher, private replica, and readiness for further coordination work. It does not switch traffic, configure a reverse connection, promote a writer, or prove recovery from host loss. When reviewing an interruption, check the receiver first and keep the active database authoritative.

## Offline review

```bash
python3 -IB deploy/standby/database/test_database.py
php -l deploy/standby/database/worker.php
```

These checks use local fixtures. For the MySQL options, see [read-only rules](https://dev.mysql.com/doc/refman/8.4/en/server-system-variables.html#sysvar_super_read_only) and [replica startup options](https://dev.mysql.com/doc/refman/8.4/en/replication-options-replica.html#option_mysqld_skip-replica-start).
