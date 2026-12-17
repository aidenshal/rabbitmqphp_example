# ApplyWeek standby review

This branch builds on `feature/production-replica-s3`. The December 16 checks demonstrated a working replica, a separate message cluster and a read-only request from the standby website's PHP client. Production continued serving users during these checks. No machine was failed over.

## What a student can show

| Machine | What we checked | Evidence to show |
| --- | --- | --- |
| Server 1, Mac VM | The original site still serves Production 1.0.12. QA and Dev login pages each return HTTP 200. A separate local HTTPS gateway forwards to the original site. | [Gateway configuration](gateway/haproxy.cfg.in) and the signed-out checks below |
| Server 2, Mac VM | MySQL 49002 holds the five Production tables and allows one TLS-required replication stream. The original backend serves users. A separate observer answers only `planner_ready` requests. | [Primary checks](roles/readiness.py) and [observer](worker/live_worker.php) |
| Server 3, separate laptop | MySQL 49003 is read-only. The local writer is locked. The standby PHP process checks the planner on its own copy and takes no customer requests. | [Read-only worker](database/worker.php), [systemd unit](database/applyweek-standby-worker.service) and the status commands below |
| Server 4, separate laptop | A private Apache instance serves the same release on loopback port 9443. A timer checks its PHP client every two minutes. The gateway on port 9444 still routes to Server 1. | [Apache restrictions](web/apache.conf), [client connection](web/connect.py) and [planner timer](web/applyweek-standby-planner.timer) |

The primary and replica reported the same checkpoint, `prod-bin.000002 2526`. This means the receiver had processed the changes through that point. The position will advance with new activity. The receiver needs its [manual unlock](../../docs/production-replica.md) after a reboot.

## Shared HTTPS address

The original Production URL remains `https://100.86.240.7/login.php`. Tailscale approved both Server 1 and Server 4 for the private `svc:applyweek` address `100.119.222.239` on TCP 443. The admin console showed both online. Each host forwards raw TCP to its own HAProxy listener on loopback port 9444. Both gateways route normal requests to the original Server 1 website. The private Apache copy on Server 4 is still separate. This provides two entrances with a shared dependency.

The Mac checked the original website, shared IP and service DNS separately against the verified classroom certificates. All 21 signed-out responses matched. The shared requests used Server 1 during the first full check. Tailscale chooses the entrance. A successful request through one does not prove traffic flowed through both. Server 4 was checked locally as well. No browser trust settings changed. Stop if a browser reports a certificate warning. Renew the original certificate before March 16, 2027 UTC and the shared certificates before March 17, updating the verified pins.

Server 1 uses `tag:applyweek-web`. Server 4 uses `tag:applyweek-web4` so its SSH rule can be restricted to the owner account and the local user `aiden` with check mode. The original owner-only SSH rule remains. The existing broad tailnet network policy still applies. Anybody it permits on the tailnet can reach the login page. No public Funnel was configured. Both devices still reported key expiry and accepted SSH after the change.

### Run the classroom check

On the original Mac run `~/git_codex/ApplyWeek-Showcase.command`. If the Mac VM logins expired, run `~/git_codex/ApplyWeek-Connect.command` first in Terminal. The [launcher](showcase.sh) uses the two existing SSH sessions and ordinary Tailscale SSH access to the other laptops. It reads [the installed roles](../hosts/role_check.py), [the standby services](check.py) and [the signed-out website](gateway/verify_entry.py). The output has no passwords, cookies or account rows. It checks the approved 1.0.12 release and certificate pins. Review those values before using it with a later release. A missing or stale check stops the demonstration. There is no automatic recovery action.

The December 16 run verified each environment's worker and collector, 20 jobs saved or updated per last import, the three log writers and all nine mirror checks. Each mirror reported 4 Dev, 6 QA and 6 Production events. The QA approval, Production installation and a separate SHA-256 check of the 1.0.12 archive all matched. See [the full demo guide](../../docs/final-demo.md) for the other requirements.

### Repeat the read-only checks

On Server 1 and Server 4, from the reviewed project directory, run the following commands.

```bash
systemctl is-active applyweek-gateway
python3 -IB deploy/standby/gateway/check_pages.py
```

All 21 responses matched. Each gateway served login, registration, release 1.0.12 and the stylesheet with HTTP 200. Dashboard, Jobs and My plan redirected signed-out visitors to login with HTTP 302. Server 4 also checked its own private Apache site. These HTTP checks use no accounts.

On Server 4, show the separate database check that runs as the standby website's operating system user.

```bash
systemctl is-active applyweek-standby-web applyweek-standby-planner.timer
journalctl -b -u applyweek-standby-planner.service -n 12 --no-pager -o cat | grep 'PASS planner_ready'
```

The [probe](worker/probe.php) loads the website's PHP library and sends an encrypted question through one member of the [three-broker cluster](broker/README.md) on Servers 1, 3 and 4. Server 2 reads the primary in a read-only transaction and returns whether listings exist. A PASS proves that round trip. Server 3 checks its own replica separately.

On Server 3, the following commands use the existing local services.

```bash
systemctl is-active applyweek-receiver applyweek-standby-worker applyweek-mq-check.timer
cat /run/applyweek-standby-worker/ready.json
sudo /usr/bin/python3 -IB /etc/applyweek-receiver/standby.py status
sudo /usr/bin/python3 -IB /etc/applyweek-mq/cluster.py status
```

On Servers 2 and 3, use the same verified copy of this branch to inspect both roles. The check reads metadata without printing any user records, database passwords or session values.

```bash
sudo /usr/bin/python3 -IB deploy/standby/roles/readiness.py
```

## What still prevents full host takeover

1. **Customer traffic still uses the original queue.** The live website and collector use `testhost/testQueue`. The separate `applyweek_live/applyweek.requests` path handles readiness checks. Server 2 polls for these requests, so a zero subscriber count is normal. Sending customer traffic here would require an authorized serving worker.
2. **Logging stays on its existing route.** Server 3's [passive check](logs/README.md) verified access to the new error queue without taking a message. The optional reader remains disabled. [Enrollment checks](retire/protect.py) verified and restricted the temporary key folders on all four hosts to root.
3. **A writer must be exclusive.** [The handoff code](roles/README.md) describes a supervised and untested change while both machines are available. An unreachable primary might still be writing. The current design refuses to promote a second writer based on a timeout. Automatic loss-of-host recovery needs a verified authority that can prevent the previous database from accepting writes, a check on missing transactions, and separate activation of the correct worker. The signed handoff helpers do not supply that authority. No automatic promotion is armed.
4. **Server 4 still needs an authorized application worker before it can serve customers locally.** The service definition is installed on Server 3 and its credential is in the encrypted receiver volume. The serving worker is static and inactive. The [gateway](gateway/README.md) requires a fresh challenge response tied to an authorized writer and an unexpired permit. The observer cannot give that proof. No permit issuer or automatic role selection is running. A real signed-in session through the new address still needs verification with a trusted certificate.
5. **The final demonstration remains on hold.** Test a real role change and return only during a separately approved window. Check the application state, single writer, replication direction, logging, route and collector afterward. The Mac hosts both Servers 1 and 2. An outage of the Mac removes both at once.

## How to explain it

“Server 2 writes the data and Server 3 keeps a read-only copy. Server 4 can load the website and ask Server 2 about job listings through a separate group of three message brokers. The two checks answer different questions. One shows the database copy is up to date. The other shows the standby website's code can reach the current primary. Both entrances still use the first website. A full takeover requires moving the application path while keeping exactly one database writable, then testing that switch and the return.”

## Review without changing a running checkout

On Server 4, review only the new standby commits with these commands.

```bash
git -C ~/git/applyweek-integration log --oneline --reverse feature/production-replica-s3..feature/production-hot-standby
git -C ~/git/applyweek-integration diff --stat feature/production-replica-s3..feature/production-hot-standby
```

The branch also includes earlier replication work. Comparing against `master` includes both milestones.
