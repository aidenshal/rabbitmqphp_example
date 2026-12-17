# Checking each server for D07, D09, D11 and D13

For the current release use `~/git_codex/ApplyWeek-Verify.command` on the Mac. It supplies the updated database checks to Servers 2 and 3. The pinned website checkouts contain the older checks. After synchronizing a checkout that includes the new replication code, you can run the following command locally as the ordinary operator.

```bash
python3 -IB deploy/hosts/role_check.py
```

The script reads systemd properties, settings and the journal. On Server 2 it checks the Production database identity through the local application socket. On Server 3 it reads the latest verified replication result. It prints labels, counts, positions and ages. It never prints row contents or credentials.

| Server | What a pass demonstrates |
| --- | --- |
| 1 | Dev and QA run from their own release directories on different ports with different RabbitMQ virtual hosts. Both Production Apache origins use the Production document root. The check verifies the Production configuration link only. The private file belongs to the web service. |
| 2 | The three PHP workers use their expected directories, broker virtual hosts and schemas. The Production identity check requires MySQL ID 49002, a writable login schema, binary logging and the dedicated application socket. The old local replica timer is disabled. |
| 3 | Each log writer has the expected broker mapping and the publisher recently updated all three snapshots. The [Production receiver](production-replica.md) is read-only and has a recent successful TLS and checkpoint result for source 49002 and receiver 49003. |
| 4 | Three enabled, active timers trigger distinct collectors. Each uses its own environment flag and virtual host. The latest journaled import for each reported a positive saved count within 26 hours. |

Servers 1, 2 and 4 also verify all three mirror timers locally. A mirror must report a matching environment and event count within three minutes of the current time, on this boot. A scheduled service may finish silently when a queue is empty. The check also requires systemd to report a successful last result.

**For a demonstration**, explain that a timer starts a program, while the program reports whether it actually finished its work. Each virtual host gives an environment its own queues, even though all three environments share four machines. Compare the three event counts on the mirror servers. Equal counts alone cannot establish equal file contents. Use the [event tracing guide](events.md) for exact ID and checksum comparisons. Separate physical clusters and an end-to-end application test are outside the scope of this check.

Exit 0 means every local check passed. Exit 1 means at least one check was inconclusive or failed. A timer may be running a check at the same instant. Retry after a minute, then investigate the named service, its configuration and journal access privately. Exit 2 indicates an unknown host, extra arguments or use of root. Avoid displaying raw journals and INI files in a recording.

Run the offline tests with `python3 -IB tests/role_check_test.py`. The tests use fixtures and temporary example INI files. The INI test needs PHP CLI.
