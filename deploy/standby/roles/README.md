# Supervised Production database handoff

**The inactive services are installed. No handoff has been run.** [handoff.py](handoff.py) covers a planned move from Server 2 to Server 3 with both machines present. The staging installer places inactive files only. No automatic promotion is enabled. Server 2 remains the writer.

A vote says which worker should run. A fence stops the old worker and database from accepting changes. We need both. In particular, a missing heartbeat could just mean a broken network. If Server 2 is unreachable, this procedure stops. It cannot prove from a timeout that the old writer has stopped or that its last committed row arrived.

## Safe preparation before the window

Run `python3 -IB deploy/standby/roles/test_stage.py` to compare file hashes and systemd paths without executing a role operation. [The enrollment tests](test_enroll.py) check the sealed packet with invented credentials. They require Python cryptography and PHP sodium.

[stage.py](stage.py) targets Server 2 and Server 3 only. In a reviewed checkout, its `check` action checks local inputs and expected services. The separate `install` action places the files, verifies systemd definitions and reloads the unit list. Existing files must match exactly. Neither action copies secrets, changes MySQL, issues a permit or starts a service. Perform any approved staging **before** generating a handoff identity or enrolling the Server 3 worker.

```bash
sudo /usr/bin/python3 -IB deploy/standby/roles/stage.py check
sudo /usr/bin/python3 -IB deploy/standby/roles/stage.py install
```

* Both machines receive `/etc/applyweek-handoff/handoff.py`. Server 2 also receives the inactive reverse monitor and timer. Its [existing installer](../worker/install.py) must already have installed the broker observer, dormant serving unit and current [serving proof](../worker/README.md). The current website and worker continue using their original queue.
* Server 3 receives [its own static serving unit](applyweek-quorum-worker.service). The installer reuses the reviewed PHP files from `/opt/applyweek-standby-worker` in a separate `/opt/applyweek-quorum-worker` directory. The serving unit can access the receiver socket through its supplementary group. The read-only probe continues independently. There is no startup target for the serving unit.
* The Server 3 unit expects two private files under `/var/lib/applyweek-receiver/vault/standby`. The [database setup](../database/README.md) created `writer.ini` for its locked local account. [The one-time enrollment](enroll.py) installed only the approved broker account and message key as `worker.json` in that encrypted volume. Its source was Server 2's root-only `/etc/applyweek-quorum-worker/worker.json`. Server 2's database credentials stayed on Server 2. Neither file belongs in a bundle or a recording.
* Before `ready` can sign, the installed Server 3 unit must be loaded, static, unchanged and inactive. The code checks both credentials and the private socket. Server 2 checks its own installed units and compares a fresh, run-specific HMAC of the worker enrollment with the signed proof from Server 3 before stopping any worker. This proves matching credentials. It does not test an authenticated broker connection or issue an authorization.

## What enrollment verified

The approved transfer used SSH with existing host keys. Server 3 generated a temporary key pair. Server 2 sealed only the three broker fields to its public key. Server 3 compared the packet checksum from a separate authenticated read, decrypted it, checked its age, run ID, account and key pair, then verified the private file on disk. It removed the temporary decryption key. The extra encrypted delivery on Server 3 was removed. The sealed sender packet in Server 2's volatile `/run` directory expires with that boot. No request was consumed and no permit was issued. Rerunning the installer after enrollment is deliberately blocked.

For a repeatable check, run `python3 -IB deploy/standby/check.py` as the regular operator on each host from the reviewed branch. Look for the original backend and separate observer on Server 2, then the read-only standby and the inactive serving worker on Server 3. Keep all role-changing commands below out of a normal demonstration.

## Review before scheduling downtime

* Confirm a verified backup, an operator on both machines, secure clocks, a working [receiver and private worker](../database/README.md), a known recovery plan, and enough log retention. The database scripts touch only the dedicated Production instances. The regular MySQL service containing Dev and QA stays separate.
* Review [the primary helper](../../continuous/primary.py), [the receiver helper](../../continuous/receiver.py) and [the comparison helper](../../../ha/production_copy.py). The handoff checks their locally installed SHA-256 values before using the existing root clients over Unix sockets. Review any drift separately. Server 2 uses 49002 and `/run/applyweek-hsb/mysql.sock`. Server 3 uses 49003 and `/run/applyweek-receiver/db.sock` inside a restricted runtime directory. Record both full MySQL UUIDs privately.
* A network administrator must confirm a working host firewall permitting **only** Server 2 at 100.103.127.97 on the Tailscale interface to Server 3 at 100.95.194.75 TCP 3313. Check the kernel enforces the systemd address rules. This script never edits firewall rules. The connection uses [certificate verification](https://dev.mysql.com/doc/refman/8.4/en/replication-encrypted-connections.html) with a single-purpose CA and Server 3's IP in the certificate. There is no network login for an application or admin account. The remote account can read the Production binary log and therefore needs protection like a database backup.
* The reviewed root-owned program belongs at `/etc/applyweek-handoff/handoff.py` on both hosts with Python 3 and python3-cryptography. Stage [the monitor](applyweek-rejoined-check.service) and [its timer](applyweek-rejoined-check.timer) in Server 2's systemd system directory, initially disabled. Reload systemd and verify the unit definitions. The three Server 2 service definitions and the Server 3 quorum worker definition must already be installed. Pause deployments and automatic worker changes for the entire maintenance window.
* **Before any role command**, drain web writes, sign-ins, imports and outstanding messages, and stop new client traffic on both broker paths. Check old and new queues for unacknowledged requests and reconcile ambiguous submissions. The operator confirms the drain. This script cannot see web traffic or independently certify the queue drain. Maintain the block until reviewed activation succeeds. The service pause includes two MySQL restarts and operator checks. Its duration has not been measured.

## Command and authorization contract

The CLI accepts one action, for example `sudo /usr/bin/python3 -IB /etc/applyweek-handoff/handoff.py inspect`. It requires the expected local hostname and operator. The read-only `inspect` action displays local identity, role flags and local log position. The `identity` action creates a private Ed25519 signing key on that machine and prints the public key and database identity for independent verification. Never transfer these private keys.

A supervisor must prepare the following private metadata on each server during a separately approved window. Use verified SSH host keys and restrict every staging file to the intended operator. Install destination files atomically as root, mode 0600. Keep the root state directory `/var/lib/applyweek-handoff` at 0700. Never place these files in Git or a recording.

1. `approval.json` in the state directory pins exactly five JSON fields. Set integer `node` to the local server ID, `uuid` to its database UUID, `peer_uuid` to the other database UUID, `peer_key` to the independently verified peer signing key in lower-case hex, and `run` to a new random 32-byte value in lower-case hex shared by both approvals. Review identities on separate trusted consoles. No host learns its peer key from a receipt.
2. Each step consumes a fresh root-only `/run/applyweek-handoff.json` with those same five fields plus `step`, boolean `supervised` and `drained` both true, and integer Unix `expires` up to five minutes ahead. The final step also requires `epoch` matching the current S3 writer permit. The operator does not create that permit. It must come from the separate [writer authority](../worker/README.md). The script neither issues permits nor manages their renewal.
3. For each completed step, securely transfer only its signed `<step>.json` from the state directory to the next host as `incoming.json` in that host's state directory. The receiver verifies the pinned signature, peer identity, planned run, previous receipt hash and a five-minute age limit. The reverse stream secret travels encrypted with a one-use X25519 exchange, HKDF and AES-GCM. Receipts contain private metadata. Never post their contents. The initial `ready` step has no incoming receipt.

## Steps for a future supervised window

| Host | CLI action | What must be true before advancing |
| --- | --- | --- |
| Server 3 | `ready` | The encrypted receiver is mounted. Its writer is locked and the existing read-only probe and forward replication timer are running. The TLS channel from 49002 has applied the observed position. |
| Server 2 | `fence` | Persistent systemd conditions block the original backend, quorum worker and observer. All three stop. The local SQL service account is locked, read-only settings survive reboot, and no app sessions or transactions remain. Server 2 signs its final file, position and five-table digest. |
| Server 3 | `reverse` | The received and applied positions equal the signed final source position. All five tables match in primary-key order. The local worker stays inhibited. The forward checker, standby probe and forward channel stop. Server 3 restarts read-only with forward autostart disabled and offers its own binary log to Server 2 over TLS. |
| Server 2 | `rejoin` | Check the fence and digest again. Lock the former stream account. Restart as a socket-only read-only receiver. Verify the reverse stream's CA, UUID, schema filters, threads, exact position and data. The reverse monitor timer takes over. |
| Server 3 | `release` | Require the signed rejoin, the same data and starting log, the live return stream and a fresh writer permit for 49003. Only now can the local SQL service account unlock and read-only mode turn off. Boot defaults remain read-only. The application worker stays inhibited. |

For grant changes the administrative session briefly lowers `super_read_only` with ordinary `read_only` still on and session binary logging off. It changes dedicated MySQL service accounts only. No SQL updates any user, password, job or session in the application tables. For details see the [MySQL read-only rules](https://dev.mysql.com/doc/refman/8.4/en/server-system-variables.html#sysvar_super_read_only).

After `release`, independently inspect both database roles, run `monitor` on Server 2, verify Server 2's old permits have expired, and confirm the new broker, credentials and lease renewal are ready. The separate supervisor must explicitly authorize the worker at `/etc/applyweek-quorum-worker/authorized` on Server 3. A supervised activation must lift **only** Server 3's quorum worker guard at `/etc/systemd/system/applyweek-quorum-worker.service.d/90-fenced.conf`, reload systemd and start the authorized worker. Keep every Server 2 guard in place. Verify a planned write reaches Server 2 before admitting traffic. This activation and user test are outside this kit.

## When something stops

Keep traffic drained. A persistent `<step>.started` marker prevents silent replay. Preserve the data directories, receipts and original configurations. Do not remove the markers, reset logs, run a stale unlock procedure or start both workers. Inspect both roles and reconcile the last applied positions before recovery. An interruption may leave both nodes read-only or require manual re-locking. Loss of the lease after release stops eligible dispatches through the worker's own checks. It does not by itself turn off SQL writes. After restart, the new primary defaults to read-only and needs supervised recovery. The original forward-only status timer and receiver unlock workflow no longer apply after reversal.

This one-way procedure depends on cooperation from the old primary and trusted administrators. It does not implement autonomous failover, automatic failback, power fencing or guaranteed lossless recovery from a host outage. Only syntax and configuration were reviewed offline. Availability and recovery times require a separately authorized exercise.
