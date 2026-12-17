# ApplyWeek standby review

This branch builds on `feature/production-replica-s3`. The review below records the checks from December 16, 2026, Eastern time. These are observations from setup, not a guarantee about future health.

## What a student can show

| Machine | What we checked | Evidence to show |
| --- | --- | --- |
| Server 1, Mac VM | The original site still serves Production 1.0.12. QA and Dev login pages each return HTTP 200. A separate local HTTPS gateway forwards to the original site. | [Gateway configuration](gateway/haproxy.cfg.in) and the signed-out checks below |
| Server 2, Mac VM | MySQL 49002 holds the five Production tables and allows one TLS-required replication stream. The original backend is active. | [Primary checks](roles/readiness.py) and [the dedicated primary](../continuous/primary.py) |
| Server 3, separate laptop | MySQL 49003 is read-only. The local writer is locked. The standby PHP process checks the planner on its own copy and takes no customer requests. | [Read-only worker](database/worker.php), [systemd unit](database/applyweek-standby-worker.service) and the status commands below |
| Server 4, separate laptop | A private Apache instance serves the same release on loopback port 9443. The additional gateway on port 9444 still routes to Server 1. | [Apache restrictions](web/apache.conf), [gateway selection](gateway/route.lua) and both groups of signed-out checks |

The primary and replica reported the same checkpoint, `prod-bin.000002 2526`. This means the receiver had processed the changes through that point. The position will advance with new activity. The receiver needs its [manual unlock](../../docs/production-replica.md) after a reboot.

The original Production URL remains `https://100.86.240.7/login.php`. Tailscale reserved `100.119.222.239` for the shared service. No host advertised the new route during this work. Each gateway accepts only loopback connections. The two service certificates were checked together on the Mac. The original site's certificate expires March 16, 2027 UTC and both gateway certificates expire March 17, 2027 UTC. Plan to renew and update pins before those dates.

### Repeat the read-only checks

On Server 1 and Server 4, from the reviewed project directory, run the following commands.

```bash
systemctl is-active applyweek-gateway
python3 -IB deploy/standby/gateway/check_pages.py
```

Each run expects HTTP 200 for login, registration, the version file and stylesheet. Dashboard, Jobs and My plan should each redirect a signed-out visitor to login. Server 4 checks the private Apache origin too. All 21 responses matched. The two gateway tests currently cover the same Server 1 application path. The independent Apache page check does not sign in or exercise its database path.

On Server 3, the following commands use the existing local services.

```bash
systemctl is-active applyweek-receiver applyweek-standby-worker
cat /run/applyweek-standby-worker/ready.json
sudo /usr/bin/python3 -IB /etc/applyweek-receiver/standby.py status
```

On Servers 2 and 3, use the same verified copy of this branch to inspect both roles. The check reads metadata without printing any user records, database passwords or session values.

```bash
sudo /usr/bin/python3 -IB deploy/standby/roles/readiness.py
```

## What still prevents full host takeover

1. **The original queue still carries requests.** The [separate broker runtime](runtime.py) is staged on Servers 1, 3 and 4. The [three-node cluster](broker/README.md) still needs private enrollment and checks. Never put the administrative cookie or generated JSON credentials in a checkout or bundle. The website and collector have separate identities. The encrypted request code has passed offline checks only.
2. **The queue path needs a live read check.** After enrollment, check the three brokers, two quorum queues and permissions. Use the [Server 2 installer](worker/install.py) with the operator's private worker JSON. It compares the dispatcher with the running release, provisions the two unit definitions and starts only the observer. The [client installer](client/install.py) and [planner probe](worker/probe.php) test the response on this separate route. The observer rejects customer requests. It may report zero subscribers because it polls the queue.
3. **A writer must be exclusive.** [The handoff code](roles/README.md) describes a supervised and untested change while both machines are available. An unreachable primary might still be writing. The current design refuses to promote a second writer based on a timeout. Automatic loss-of-host recovery needs a verified authority that can prevent the previous database from accepting writes, a check on missing transactions, and separate activation of the correct worker. The signed handoff helpers do not supply that authority. No automatic promotion is armed.
4. **The shared entry point needs activation.** [The gateway guide](gateway/README.md) covers tagged hosts, Tailscale approval, client trust and health checks. The existing web identities have not been changed. The Server 4 route requires a working, authorized backend. An observer response alone is insufficient. Confirm a real signed-in session through the shared URL after authorization.
5. **The final demonstration remains on hold.** Test a real role change and return only during a separately approved window. Check the application state, single writer, replication direction, logging, route and collector afterward. The Mac hosts both Servers 1 and 2. An outage of the Mac removes both at once.

## How to explain it

“Server 2 writes the Production data. Server 3 continuously reads its changes and applies them to a separate database. I can show matching log positions and a running PHP process that reads the copy. Server 4 has the website ready on its own computer. The website and database checks prove those parts are running. To claim hot standby, I still need to demonstrate that a user can keep working on the shared address after the active machine becomes unavailable, with only one writer accepting changes.”

## Review without changing a running checkout

On Server 4, review only the new standby commits with these commands.

```bash
git -C ~/git/applyweek-integration log --oneline --reverse feature/production-replica-s3..feature/production-hot-standby
git -C ~/git/applyweek-integration diff --stat feature/production-replica-s3..feature/production-hot-standby
```

The branch also includes earlier replication work. Comparing against `master` includes both milestones.
