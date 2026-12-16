# ApplyWeek · December 16 release and demonstration

[Production login](https://100.86.240.7/login.php) uses Tailscale and the verified classroom certificate. Keep the same address throughout login and logout. The Mac verification used the public certificate, with no browser trust changes.

**Scope.** Six earlier issues plus nine final items give 15 common requirements. The December proposal adds three personal features. The final list appears in RestOfDeliverables2.mov at 11:12–11:48. RestOfDeliverables1.mov at 00:20 shows the cluster layout. Extra credit is excluded.

**Progress.** Eleven common items have evidence across the requested scope. D09 and D11 run with shared infrastructure. D10 covers process failures only. D12 still has seven older credentials to review. All three personal features are deployed and were tested with separate students in Dev and QA. The [presentation guide](showcase.md) has commands, a spoken explanation, plain language and exact sources for all 18 topics.

**What to demonstrate honestly.** Show D09 as three logically separate environments, D10 as recovery from one process failure, and D11 as continuous replication on one host. The owner requires Production account data to stay on Server 2. A Server 2 outage would take down the writable database and its copy. Show the isolated takeover exercise separately. The instructor decides whether shared hosts satisfy the cluster and standby language.

## Start here on the Mac

```bash
cd ~/git_codex/ApplyWeek
bash deploy/operate.sh verify 1.0.12
open ../ApplyWeek-Release.html
```

The verification command uses normal SSH access and checks that each local review branch matches. It reads the installed services, imports, package records and public pages. It writes private test reports and refreshes the dashboard. It leaves accounts, firewall rules and services unchanged. Open the local report again after each refresh. The dashboard timestamp comes from Server 1. During verification, Servers 1 and 2 were about 31 minutes behind Servers 3 and 4. Use IDs to follow events across machines.

**Evidence for this release.** The frontend archive came from `372bee98a0464e480e404e9206a207a8ed1e42b1`. Later source commits improved the rollout, tests and demonstration. Dev passed, QA approved the same archive under the owner's conditional authorization, and Production received the identical SHA-256.

```text
1.0.12  4eae446e4d549bd0e27e27f9dc01cb80d236b325a9a7caef3a83b69cbb20c51c
```

The previous Production website, 1.0.10, remains available for rollback. The backup check restored and rehearsed the additive planner migration before each database upgrade. Reverting the website leaves database changes intact. See [operation and rollback steps](operations.md).

## Six foundational items

| Item | What to explain and demonstrate |
|---|---|
| D01 · Apache | Show the Production version and login page. The public Apache gateway forwards HTTPS requests to the selected local Apache process. Both returned 1.0.12. |
| D02 · Backend and MySQL | Server 2 listens for MySQL on 127.0.0.1 port 3306. Show the three workers and both planner tables ready in each environment. The private replica has no TCP listener. Servers 1, 3 and 4 each received refusals on ports 3306 and 33060 on Server 2 over Tailscale. The site gets data through a worker. |
| D03 · RabbitMQ | Follow a student login or an import. Server 3 routes the request and a reply ID links the answer to its caller. The Dev and QA readiness checks send actual requests. |
| D04 · External data | Server 4 fetched real NYC jobs and the worker confirmed 20 postings in each environment. The private preview imported the same 20 twice and kept 20 distinct jobs with the same first-seen dates. A timeout now reports failure to systemd. |
| D05 · Firewalls | All four UFW reports show active, default-deny incoming policy and explicit MySQL rejection. Show the redacted summary below. The service was active on every host in the follow-up check. The rule reports are dated snapshots. |
| D06 · Sessions | A wrong password failed in Dev and QA. The owner signed in through Production HTTPS, opened Jobs and My plan, logged out and saw the protected plan redirect to login. Signed-out checks covered all three protected pages. |

## Nine final items

| Item | What to explain and demonstrate |
|---|---|
| D07 · systemd | Show the enabled workers, web processes, publisher, three writers, nine mirror timers and three collection timers. From Server 4, show the last successful import and next scheduled times. Production runs at noon New York time, Dev at 12:10 and QA at 12:20. The new Dev and QA services ran during rollout. The [host audit](role-check.md) checks that each timer has a recent completed import. A separate timer monitors the Production copy every minute. |
| D08 · Deployment | Compare the approved and served package above. Show the report's release history. Rehearse a rejected package and rollback with the offline test. The prior site remains available. |
| D09 · Logically separate environments | Dev, QA and Production use separate sites, broker namespaces, databases, collector settings and logs. The two QA accounts and their duplicate event stayed in QA. Machines are shared. Separate physical clusters remain unverified. |
| D10 · Hot standby · partial | Production has two enabled local Apache origins and a monitor. Show the active route and the X-ApplyWeek-Origin header. An isolated test demonstrated takeover both ways. The [broker and worker pair](broker-pair.md) handles new reads in a lab. Both live origins depend on Server 1 and the live broker is single. |
| D11 · Live replication on Server 2 | The [read-only copy](production-replica.md) restarted and matched all five Production tables. Only the login schema was applied. The shared source can send other events through the private relay log. After an authenticated visit the checked position advanced from 2244408 to 2245785 in binlog.000058. [Writer takeover](standby.md) ran only in isolation. |
| D12 · Password storage · partial | New signups use password_hash and logins use password_verify. The count-only audit recognized 5 of 5 Dev, 5 of 5 QA and 9 of 16 Production values. Seven older Production formats need private review. Unknown format alone cannot establish plaintext storage. No passwords were reset. See [the audit and recovery procedure](password-maintenance.md). One older format could still work. The owner could not confirm which records are unused. |
| D13 · Distributed logging | Each sanitized error gets an ID. Server 3 publishes separate snapshots. All nine mirrors matched the central checksums during promotion. The later check showed 4 Dev, 6 QA and 6 Production events on each host. Follow a QA ID with [these steps](events.md). |
| D14 · HTTPS | The gateway redirected HTTP with 308. The Mac verified an HTTPS 200 response with the self-signed public certificate. It expires March 16, 2027. Renew it before expiry and verify the replacement fingerprint privately. |
| D15 · Responsive design | Demonstrate populated jobs in Chrome at 320, 390, 768 and 1366 pixels. Search by ID, agency and level. Show combined search, an empty result, reset and preservation of a filter after saving. The [browser rehearsal](live-smoke.md) passed those checks. |

## Three proposal features

Two labeled test accounts remain in each of Dev and QA. Production checks used an existing account. For the presentation use separate browser profiles and invented accounts in the disposable preview or QA.

| Feature | How it works | What to show |
|---|---|---|
| P1 · Preferences | The worker stores career level and keywords against the verified student's ID. | Choose preferences during registration. Edit them on the dashboard and sign in again. The other student's choices stay private. |
| P2 · Weekly recommendations | Since Monday midnight in New York, newly collected jobs can match a selected level and any comma-separated term in a title or agency. The planner excludes jobs already acted on. A blank preference shows recent jobs. | Use an agency from a current listing. Show the same matches for two students with the same level, then change one person's filters. Older migrated rows use their prior collection date as an estimate. |
| P3 · My plan and History | Each student and city job ID has its own latest decision. Older saves, applications and dismissals appear in History. | Save a job and mark it applied. Show History and a second student's unchanged plan. Undo a dismissal. Marking a job applied records a decision in ApplyWeek. Students still submit applications through NYC. |

## Network review for D05

These are observed UFW rules from December 16. An allow rule alone cannot establish that an application is listening. Tailscale routing and its own access settings also affect reachability.

| Host | Observed policy | Follow-up |
|---|---|---|
| 1 · Web | Allows HTTP and SSH, plus two source-specific broker rules. The working HTTPS path uses Tailscale. | Review whether old broker allowances still serve a purpose. Use the private site address. |
| 2 · Worker | Allows SSH. MySQL listens locally and UFW rejects both MySQL ports. | Keep SQL local to its worker. |
| 3 · Messaging | Allows SSH and lists AMQP and management rules on the Tailscale interface. | Confirm management access is limited to intended administrators. |
| 4 · Source | Allows SSH on the Tailscale interface. | Show the successful outbound collection through the service journal. |

Servers 1–3 have SSH rules without a source restriction in UFW. Review intended administrative routes and recovery access before tightening them. No firewall rule was changed during this check. The full reports remain private on the corresponding servers.

## Safe rehearsal commands

Run from the reviewed checkout as an ordinary user. Use the labs for failure demonstrations. Never stop live services for the recording.

| Where | Command | Demonstration |
|---|---|---|
| Mac | `bash deploy/demo.sh` | Wait for READY and open the temporary preview. Stop it with Control-C. |
| Mac | `bash tests/check.sh` | Syntax, planner rules, failed imports, logging, releases and rollback. |
| Server 1 | `python3 -B tests/stack_lab.py --city` | Two real NYC imports into a private database, two students and a duplicate event. Use --run instead for invented listings. |
| Server 1 | `python3 -B tests/https_lab.py` and `python3 -B tests/pair_lab.py` | HTTPS checks and same-address web takeover in both directions. |
| Server 1 | `python3 -B tests/broker_pair_lab.py --run` | Two broker and worker pairs handle new reads. Queued messages are separate. |
| Server 1 | `python3 -B tests/snapshot_lab.py --run` | Nine private log copies through a temporary broker. |
| Server 2 | `python3 -IB tests/production_copy_lab.py --run` | Isolated mixed-schema writes, write rejection and catch-up. |
| Server 2 | `python3 -B ha/replica_lab.py --run` | MySQL 8.4, PHP and mysqli demonstrate replication and read-only rejoin. |
| Server 4 | `php datasource/collect_jobs.php --preview` | Fetch the city feed without sending a RabbitMQ import. |

Keep real usernames, cookies, password values, private settings, network rules and backups out of recordings. Show the environment name, version, selected counts and checksums instead.
