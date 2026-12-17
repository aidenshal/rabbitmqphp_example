# D11 · Continuous Production replication from Server 2 to Server 3

**What I would say in class**

“Server 2 runs a dedicated MySQL database for Production. When I log in, my app creates a session. When I log out, it revokes the session. MySQL records those changes in its binary log. Server 3 receives that log over an encrypted connection and applies the changes to its own read-only database. I compare the log file and position to check that the second machine has caught up.”

**In simpler terms**, Server 2 saves changes and Server 3 keeps a second copy up to date. The position tells me how far the copy has read and applied. A copy can briefly fall behind. The application still needs Server 2 to take writes.

## Show it in two minutes

1. On the Mac, run the command below. Enter SSH and sudo passwords off camera. Show the active stream count, file and position from Server 2, then the result from Server 3. Look for `ok`, `read_only` and `tls` set to true and a recent lag reading.
2. Open [ApplyWeek over HTTPS](https://100.86.240.7/login.php). Use a designated account. Open Browse jobs and My plan. Sign out and return to `/plan.php`. Show the redirect to login. Keep credentials, real names and cookies off screen.
3. Run the command again. The source should have advanced. The receiver must reach at least that checkpoint. If the file changed, use the new file number as well as the position. A busy site can produce additional writes. A position alone cannot identify an individual transaction.

```bash
cd ~/git_codex/ApplyWeek
bash deploy/operate.sh replica-check
```

On Server 3 the ordinary operator can show recent progress without displaying any account data.

```bash
systemctl is-active applyweek-receiver.service applyweek-receiver-check.timer
journalctl -b -u applyweek-receiver-check.service -n 24 --no-pager -o cat | grep '"read_only"' | tail -3
```

During the December 16, 2026 move the worker paused for **1.1 seconds**. That measures the time until the worker started again, not the length of any individual user's interruption. All **248 rows across five tables** matched before startup. The first applied position was `prod-bin.000002 158`. After a real login and logout, the receiver showed `prod-bin.000002 2526` and reported zero seconds of lag. The operator also confirmed that the cross-host checkpoint command passed. These observations describe that run. Always show fresh output.

## Where the data goes

| Component | What to point to |
| --- | --- |
| Server 1 | The website sends application requests through RabbitMQ. During the move, a direct connection from Server 1 to the private replication port was blocked. |
| Server 2 · Dev and QA | The original `mysql.service` still runs the two non-Production environments. A retained copy of the old Production schema is stale. Its former service login and old local replication login were locked. |
| Server 2 · Production | MySQL ID `49002` serves the `login` schema. The worker connects locally through `/run/applyweek-hsb/mysql.sock`. The existing unit name `applyweek-hsb.service` was kept to reuse the memory allocation and AppArmor policy. It now runs the writable primary. Its former monitoring timer is disabled. |
| Server 3 | MySQL ID `49003` runs under `applyweek-receiver.service`. It stores data on a separate 2 GiB LUKS2 volume, with a local socket and no listening database port. The service pulls changes from Server 2. Its timer checks progress about once a minute. |
| Server 4 | The collector still goes through the broker. It needs no remote SQL login. |

The five tables are `users`, `sessions`, `applyweek_jobs`, `applyweek_preferences` and `applyweek_actions`. Dev and QA use a different MySQL process and a different log. The dedicated source has only one application schema. A second set of filters restricts the receiver to `login`.

**Network boundary.** The application account is local only. There is one deliberate exception for replication. The source binds port 3312 to Server 2's Tailscale address. Systemd permits only Server 3's address. The replication account is restricted to that peer and requires TLS. The receiver checks the private CA and source identity. The connection was tested with TLS 1.3. Describe the exception explicitly if a rubric says “no remote access.” No public or remote application SQL service was added.

## Code walkthrough

- [primary.py](../deploy/continuous/primary.py) checks the old copy and saves the original settings and a consistent backup. `configure_primary()` creates a fresh data directory. `cutover()` stops the Production worker, blocks the old service logins, copies the data and checks the app connection. It changes the worker dependency to the dedicated service. `delivery()` seals a fresh dump and its exact start position for the receiver.
- [receiver.py](../deploy/continuous/receiver.py) sets up the encrypted volume, restricted MySQL service and monitoring timer. `receive()` validates the packet and compares a digest of deterministic row exports before starting replication. `status()` checks the exact source, filters, TLS settings, both replication threads, read-only state, five tables and the requested position. The I/O thread receives changes. The SQL thread applies them.
- [operate.sh](../deploy/operate.sh) passes only the validated checkpoint between the two status commands. [role_check.py](../deploy/hosts/role_check.py) checks running services and recent evidence. The [MySQL reference](https://dev.mysql.com/doc/refman/8.4/en/replication-functions-synchronization.html) explains the position wait used for this check.
- [Database maintenance](db-install.md) uses the root-owned marker `/var/lib/applyweek-primary-ready` to select the dedicated instance. Never restore a stale connection setting over a live writer. Once the new writer starts, recovery requires checking all later writes.

## Recovery after a restart

**After Server 3 reboots**, unlock the receiver manually in Mac Terminal. The receiver passphrase is separate from the earlier [one-time snapshot](production-seed.md). Keep it in your password manager. The mounted receiver will resume from its stored position.

```bash
~/git_codex/ApplyWeek-Unlock-Receiver.command
~/git_codex/ApplyWeek-Check-Replica.command
```

The equivalent unlock command on Server 3 is `sudo /usr/bin/python3 -IB /etc/applyweek-receiver/receiver.py unlock`. The passphrase stays in Terminal. If the source is temporarily unavailable, keep the replica read-only. Check Tailscale, clocks, disk space, the TLS certificate and the last error numbers. The source retains binary logs for seven days under the configured policy. If the required log is gone, plan a fresh consistent copy. Never guess a log position, skip a transaction or use the static snapshot as a live source. The private certificate was issued for two years. Review its expiry in advance.

The original locked snapshot remains separate. The previous database and root-only migration backups remain on Server 2 for recovery. Temporary transfer packets were removed after import. Application account records were preserved. Do not share backups, settings, passphrases, private keys or database files in Git.

**Limits.** Replication is asynchronous. Deletions also replicate, so keep independent backups. No live failover, promotion, outage simulation or reboot test was performed. Server 3 does not take writes automatically. Server 1 and Server 2 both depend on the Mac. See the [standby guide](standby.md) for the remaining service-level work.
