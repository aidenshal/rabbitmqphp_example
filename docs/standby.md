# What the standby demos prove

Guide 1 at 05:45, 07:30 and 08:40 describes a running partner, health checks and exchanging roles. At 11:15–11:48 replication is a separate deliverable. Guide 2 at 00:53 requires original takeover logic for Production. The diagram shows a second frontend and a second backend, including the queue manager.

## Web roles

Run `python3 -B tests/https_lab.py` on Ubuntu Server 1. Two PHP processes render the real login template with distinct test markers. Both stay up behind one isolated HTTPS gateway. The test stops only processes it owns. It verifies that one miss changes nothing, two misses switch traffic on the same URL, the returning partner stays on standby, a second failure swaps roles, and no healthy partner yields 503. No user signs in during this rehearsal.

The monitor checks the title and status at login.php. It selects one route atomically and Apache forwards new requests to that node. This is an application process health check. A working login screen does not establish database or broker health. No POST is replayed.

For a Production pair, provide two independent private web origins at the same reviewed release, behind one gateway. The example expects private loopback endpoints 9101 and 9102, which can terminate protected tunnels. The origins must only accept gateway traffic. Configure each origin to set HTTPS on for the trusted, TLS-terminated route so PHP uses Secure cookies. Never trust a client-supplied scheme header. Check the cookie on each origin via the gateway. The built-in PHP server is for the test only.

The [installed web pair](web-pair.md) uses a dedicated monitor account. The installer verifies the route file as Apache’s own user before changing the gateway. The first attempt briefly returned 503 because Apache could not read the old private directory. Automatic rollback restored direct HTTPS. The fixed installer passed and an authenticated student checked the gateway. Removing that optional include and reloading restores the direct TLS site. Monitor and gateway are single points of failure. A database failure still needs its own recovery path.

## Live database copy

Server 2 runs the primary and a private read-only receiver with a separate service identity. [Verify the running copy](production-replica.md) before moving to the next exercise. The copy applies the Production tables only. The shared change stream may also contain Dev and QA events until they are filtered. The owner requires account data to remain on Server 2. No independent database host or automatic writer promotion is enabled.

## Database roles in the isolated exercise

Run `python3 -B ha/replica_lab.py --run` from the checkout as a regular user on Server 2. It needs Ubuntu MySQL 8.4, PHP CLI and mysqli. It starts two temporary MySQL instances with their own directories, private sockets and local ports. Both use the project's SQL migrations. The test creates fresh credentials and loads only PHP code into the temporary folder. It never needs a real account, application configuration or access to the running database.

1. **A writes, B copies.** Alex and Sam register and sign in using ApplyWeek's actual PHP backend. Alex saves job 101. Only the `login` database replicates. The lab inserts separate Dev and QA job rows on each writer, then checks that each stays in its original database instance.
2. **Planned switch to B.** The controller makes A read-only and confirms B has received the last transaction before enabling writes. Alex and Sam reuse their original sessions. Their preferences and listings are still there, and only Alex sees the saved job. Alex marks it applied.
3. **Unexpected loss of B.** The lab stops its own B process. After two failed checks, the controller confirms B has stopped and A has the last known transaction. A takes over. Alex now sees job 101 in History and dismisses job 102. Both students log out and their original sessions stop working.
4. **B rejoins.** B restarts read-only and receives the new dismissal and session revocation. The controller checks Alex's decisions and revoked session directly on B, then shuts down both temporary instances.

In simple terms, a copy is useful only if the student can continue where they left off. The exercise proves that behavior for controlled process loss on one machine. The controller owns both processes and no other writes are in flight. In a real network outage, losing contact does not prove that the original writer has stopped or the latest transaction has reached the spare.

## Before a real host switch

The four existing machines already have frontend, backend, broker and data collection roles. This project has no provisioned independent Production backup pair. Both lab processes on one host disappear if that host fails. Do not describe these tests as a Production failover. An extra process or two VMs sharing a laptop still share physical risks.

- Decide where the backup services will run without weakening the DMZ or putting the primary and all backups in one failure domain. Obtain approval for the topology.
- Separate the Production MySQL instance from the Dev and QA databases before using instance-wide read-only controls. Applying the lab fence to today's shared Server 2 instance would also stop Dev and QA writes.
- Take a private, consistent Production backup and verify a restore. Seed a partner with a unique server ID and UUID. Use restricted encrypted replication connections between those two DB endpoints only. Application SQL stays local to each worker. Verify current GTIDs, both replication threads, transaction filters and marker isolation before a switch. Check DDL separately. See [MySQL replication filtering](https://dev.mysql.com/doc/refman/8.4/en/replication-rules.html).
- Provision a reachable backup broker with equivalent vhosts, permissions, exchanges and queues. Prevent old consumers or delayed clients from writing to a superseded database. A timeout alone is insufficient proof that the previous writer has stopped. Independent fencing and confirmation that acknowledged data has arrived are required before unattended writer changes. If either check fails, leave the standby read-only.
- Rehearse the same URL, fresh login, an existing session, saving a job, logout, and the old partner returning as a standby. Preserve timing and logs. Keep collector writes paused until only one confirmed writer handles messages.
