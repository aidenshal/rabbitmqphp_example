# Checking each server for D07, D09, D11 and D13

Run this from the checkout on each Ubuntu server as the regular operator. Servers 1 to 3 use `~/git/applyweek-rollout`. Server 4 uses `~/git/applyweek-collector-fix`.

```bash
python3 -IB deploy/hosts/role_check.py
```

The script reads local settings, systemd properties and the system journal. It does not restart services, run imports, connect to a database, submit forms or open event files. It prints fixed labels, counts and ages. The operator needs permission to read the journal.

| Server | What a pass demonstrates |
| --- | --- |
| 1 | Dev and QA run from their own release directories on different ports with different RabbitMQ virtual hosts. Both Production Apache origins use the Production document root. The check verifies the Production configuration link only. The private file belongs to the web service. |
| 2 | Each running worker uses the expected working directory, linked settings, virtual host and database name. Production uses `testhost` and `login`. Dev and QA each use their own names. The read-only receiver is running. Its latest health check reached a primary checkpoint and confirmed the login schema, TLS and local socket. Use the [private comparison](production-replica.md) for row equality. |
| 3 | Each active log writer has its own environment and virtual host mapping. The latest journaled publisher run reported all three snapshots together within three minutes. |
| 4 | Three enabled, active timers trigger distinct collectors. Each uses its own environment flag and virtual host. The latest journaled import for each reported a positive saved count within 26 hours. |

Servers 1, 2 and 4 also verify all three mirror timers locally. A mirror must report a matching environment and event count within three minutes of the current time, on this boot. A scheduled service may finish silently when a queue is empty. The check also requires systemd to report a successful last result.

**For a demonstration**, explain that a timer starts a program, while the program reports whether it actually finished its work. Each virtual host gives an environment its own queues, even though all three environments share four machines. Compare the three event counts on the mirror servers. Equal counts alone cannot establish equal file contents. Use the [event tracing guide](events.md) for exact ID and checksum comparisons. Separate physical clusters and an end-to-end application test are outside the scope of this check.

Exit 0 means every local check passed. Exit 1 means at least one check was inconclusive or failed. A timer may be running a check at the same instant. Retry after a minute, then investigate the named service, its configuration and journal access privately. Exit 2 indicates an unknown host, extra arguments or use of root. Avoid displaying raw journals and INI files in a recording.

Run the offline tests with `python3 -IB tests/role_check_test.py`. The tests use fixtures and temporary example INI files. The INI test needs PHP CLI.
