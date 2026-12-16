# Server 2 · Show the running database copy

**What to say.** “One MySQL process accepts writes. Another reads the first process’s change log and applies Production updates to a read-only copy. Both run on Server 2 because account records must stay on that machine. The check tells me whether the copy reached a particular transaction. Switching writers is a separate operation I demonstrate with practice data.”

**In everyday terms.** One person writes in a notebook. A second person keeps a copy in the same room. They can compare their pages, but losing the room would still cost both copies.

## Show the live result

On Server 2, use your ordinary account. Keep the screen on the filtered output.

```bash
cd ~/git/applyweek-rollout
python3 -IB deploy/hosts/role_check.py
systemctl is-active mysql applyweek-hsb applyweek-hsb-check.timer
journalctl -b -u applyweek-hsb-check.service -n 20 --no-pager -o cat | grep '^PASS ' | tail -2
ss -ltn | grep -E ':(3306|33060) '
```

The role check requires the most recent health job to have succeeded within three minutes. The journal excerpt is supporting evidence only. The timer runs the check once a minute. Both database ports should show only 127.0.0.1. The second MySQL process uses a private Unix socket and has no listening TCP port.

For a deeper check, enter sudo privately on Server 2. This runs a new comparison in memory and displays no rows.

```bash
sudo /usr/bin/python3 -IB /etc/applyweek-hsb/production_copy.py --compare
```

Look for matching rows across all five application tables, running I/O and SQL threads, TLS, the Production schema and the applied binary log checkpoint. This compares two snapshots in sequence, so retry in a quiet moment if new writes occur during the comparison. When checking during a live presentation, avoid running an import at the same time.

## Which code does what

| File | Explain it this way |
| --- | --- |
| [deploy/db/standby.py](../deploy/db/standby.py) | Checks that the source matches the expected environment. Creates a dedicated non-login service account, private data directory and root-only management settings. Installs the units only for the new copy. |
| [ha/production_copy.py](../ha/production_copy.py) | `seed_spare` takes a consistent snapshot of the five tables and the log position. `verify` checks the source identity, one channel, filters, running threads, local-only socket and read-only flags. It waits for the source checkpoint and optionally compares the rows. |
| [deploy/db/standby.conf](../deploy/db/standby.conf) | The second instance has its own server ID. Its filters apply `login` tables. It starts with writes blocked, network listeners disabled and bounded relay logs. |
| [deploy/db/standby-apparmor.conf](../deploy/db/standby-apparmor.conf) | Gives the receiver access to its own data, socket and public CA. Its private service identity and policy are separate from the primary. |
| [systemd/applyweek-hsb.service](../systemd/applyweek-hsb.service) | Starts and supervises the local copy. Only a loopback connection can reach the source from this service. |
| [Health service](../systemd/applyweek-hsb-check.service) and [timer](../systemd/applyweek-hsb-check.timer) | Check the copy without changing either database. A failure goes to the system journal. |

The primary has Production, Dev and QA schemas. Row-based messages from the shared binary log can pass through the private relay log before the replica filters them. Only the Production tables were present after catch-up. A requirement to exclude even temporary non-Production events from the log stream calls for a separate Production source instance. See [MySQL’s filtering rules](https://dev.mysql.com/doc/refman/8.4/en/replication-rules.html).

## Rehearse failure without interrupting anyone

Run these one at a time as the regular operator on Server 2. They create their own short-lived databases and use synthetic accounts.

```bash
python3 -IB tests/production_copy_lab.py --run
python3 -B ha/replica_lab.py --run
```

The [first lab](../tests/production_copy_lab.py) writes in all three environments, including a qualified table with a different default database. It checks write rejection on the copy, stops that copy, changes a row, restarts it and compares the data. The [second lab](standby.md) demonstrates a controlled role switch, logout and read-only rejoin. The live service never promotes a writer automatically. Both live database processes still share one host, disk and power supply. Independent host recovery would require a different approved location for account data.

## Operator notes

The initial installer is a one-time action. Do not rerun it for a demonstration. It refuses an existing installation. On an eligible new Server 2 installation, first run `sudo /usr/bin/python3 -IB deploy/db/standby.py check` from the checkout. The Mac operator command is `bash deploy/operate.sh replica-install`. Keep client settings and the relay directory private. The loopback replication user is limited to encrypted replication and can read the source change stream. Keep account keys and backup contents out of source control.

If the health check fails, keep Production on the primary, read the last check and confirm the primary and receiver services are active. Check the exact source, lag and error numbers privately before doing any repair. Avoid skipping events, moving the source position by hand, promoting a stale copy or switching the shared primary into read-only mode. An unwanted write or deletion can also replicate. Retain the separate [backup and restore procedure](db-install.md).
