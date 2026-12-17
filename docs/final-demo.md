# ApplyWeek final demonstration

The [course checklist](course-checklist.md) covers **15 common requirements**. The December proposal adds **3 personal features**. The checks below describe release **1.0.12** and the later standby work. Three limits matter for grading. The environments share hardware, a full Production takeover has never been tested, and seven older credentials still need verification.

**Opening line**  “ApplyWeek helps students choose which NYC jobs to apply for this week. Server 4 collects jobs, Server 3 routes messages, Server 2 stores the data and Server 1 serves the website.”

Use the reviewed project directory for relative commands. On the Mac it is `~/git_codex/ApplyWeek`. Label each screen Production or QA. Use two invented QA accounts in separate browser profiles. Pause recording for passwords and sudo prompts. Hide real usernames, browser cookies, private configuration and raw logs. These checks require no outage, promotion, rollback or password reset.

## Start with the read-only demonstration

On the Mac, run `~/git_codex/ApplyWeek-Showcase.command`. If the two Mac VM logins have expired, run `~/git_codex/ApplyWeek-Connect.command` first. The check uses no browser passwords. It verifies the three HTTPS addresses with the approved public certificates. It then checks the four machines using SSH. A PASS is evidence for the services shown. It does not sign in, submit forms, force an outage or promote the replica.

**How to explain the results**  “An HTTP 200 tells me the public page loaded. An HTTP 302 on a protected page sends a signed-out visitor to login. The database log position shows how far the copy has caught up. The queue check tells me how many copies of each standby queue are online.”

The December 16 review found evidence for 12 common requirements and all three proposal features. D09, D10 and D12 have limits spelled out below. The instructor determines how shared hardware and partial demonstrations count.

## The six foundational requirements

### D01 · Functional website and server

“Apache receives a request and runs PHP to build the page.” On Server 1 run `systemctl is-active apache2 applyweek-router applyweek-origin@9101 applyweek-origin@9102`. Show `/version.txt` and the login form on the [original Production site](https://100.86.240.7/login.php) using its verified certificate. Point to the [Apache configuration](../deploy/https/applyweek.conf) and [login page](../sample/login.php).

### D02 · Restricted database access

“The web server sends requests to a worker. Only the worker needs a local application connection to MySQL.” On Server 2 show the socket in [the database constructor](../login.php.inc) and run `sudo /usr/bin/python3 -IB /etc/applyweek-hsb/primary.py status`. Expect five tables and one stream. The [dedicated primary](../deploy/continuous/primary.py) allows a remote connection from Server 3 for TLS replication on port 3312. Server 1 was blocked. Disclose this exception when explaining “no remote access.”

### D03 · Inter-service communication through RabbitMQ

“The website sends a request. A matching ID tells it which reply belongs to that request.” Point to `reply_to` and `correlation_id` in [send_request](../rabbitMQLib.inc) and the [worker dispatcher](../testRabbitMQServer.php). On Server 3 run `sudo rabbitmqctl -q list_queues -p applyweek_qa name messages consumers`. Then open Browse jobs in QA. The queue count shows subscribers and backlog. The page demonstrates the application response.

### D04 · Data collection through code

“The collector asks NYC Open Data for up to 20 external Student or Entry-Level postings. The worker updates matching city job IDs.” On Server 4 run the [collector](../datasource/collect_jobs.php) in preview mode. Preview fetches public data only. The second command shows a previous worker-confirmed import. Find an existing job ID in Browse jobs. The feed can change between runs.

```bash
php datasource/collect_jobs.php --preview
journalctl -u applyweek-collector.service -o cat --no-pager -n 60 | grep '^Saved/updated ' | tail -1
```

### D05 · Firewalls with reject rules

“Each server limits incoming traffic. An explicit reject rule refuses a matching connection.” Run this filtered check on each machine. The [earlier firewall review](course-checklist.md#network-review-for-d05) found active UFW, default-deny incoming traffic and explicit MySQL rejects. Use today's output for current counts.

```bash
report=$(sudo ufw status verbose) && printf '%s\n' "$report" | awk '/^Status:|^Default:/ {print} /REJECT/ {n++} END {print n+0, "reject rules"}'
```

### D06 · Authentication and sessions

“After I sign in, the worker checks my session on protected pages. Signing out revokes it.” Use a QA test account. Show a rejected password, a successful login and My plan. [Log out](../sample/logout.php), then revisit `/plan.php`. Show the redirect to login. Reference `validateLogin`, `validateSession` and `logoutSession` in [login.php.inc](../login.php.inc).

## The nine remaining common requirements

### D07 · systemd

“A service runs a program. A timer tells systemd when to start a scheduled program.” Show [the service definitions](../systemd/) and the [role checker](../deploy/hosts/role_check.py). On Server 4 run `systemctl list-timers --all --no-pager 'applyweek-collector*'`. Compare the last run to D04. A one-time collector normally sits inactive between runs.

### D08 · Version control, deployment and rollback

“Git identifies the source. The checksum confirms Production received the package QA approved. A link keeps the previous website available.” On Server 1 compare the two version and SHA-256 records. Show the release and its predecessor. Point to `stage_production` and `production` in [release.py](../deploy/release.py). The [offline release test](../tests/release_test.py) demonstrates rollback in temporary folders. Website rollback leaves database changes intact.

```bash
cat ~/applyweek-deploy/qa/last-good /srv/applyweek/prod/published/last-installed
sha256sum ~/applyweek-packages/applyweek-frontend-1.0.12.tar.gz
readlink /srv/applyweek/prod/published/{current,previous}
git -C ~/git/applyweek-integration log -1 --format='%h %s' "$(cat /srv/applyweek/prod/published/current/SOURCE_COMMIT)"
```

### D09 · Dev, QA and Production

“Each environment has its own website target, worker, queue space, database and logs.” Run `python3 -IB deploy/hosts/role_check.py` as the ordinary operator on each host, using the [current checker](role-check.md). Earlier checks found that each application account saw its own five tables and zero tables in the other two databases. This demonstrates **logical isolation on four shared machines**. Servers 1 and 2 share one Mac.

| Environment | Web port | RabbitMQ virtual host | MySQL database |
| --- | ---: | --- | --- |
| Dev | 8085 | `applyweek_dev` | `applyweek_dev` |
| QA | 8083 | `applyweek_qa` | `applyweek_qa` |
| Production | 443 | `testhost` | `login` |

### D10 · Production hot standby

“Server 4 has a second website. Its PHP client connects to one member of a three-broker cluster. An observer on Server 2 answers the read-only request. Server 3 independently checks its database copy.” Show the [standby architecture and current shared-address status](../deploy/standby/README.md). On Server 3 inspect the two replicated queues. On Server 4 show a recent successful planner reply. The [observer](../deploy/standby/worker/live_worker.php) polls, so zero subscribers is expected.

```bash
# Server 3
sudo /usr/bin/python3 -IB /etc/applyweek-mq/cluster.py status
# Server 4
journalctl -b -u applyweek-standby-planner.service -n 12 --no-pager -o cat | grep 'PASS planner_ready'
```

**Limit**  Customer requests still use the original queue. The separate path checks readiness. Both gateways are approved for the shared address and forward to Server 1. The second website is private and the Server 3 serving worker is installed but inactive. An automatic switch, a real takeover and a return have not been demonstrated.

### D11 · Production-only database replication

“Server 2 records changes and Server 3 applies them over TLS to a read-only copy. Dev and QA stay outside that stream.” On the Mac run `~/git_codex/ApplyWeek-Standby-Status.command` while its SSH sessions are open. The showcase also reports the latest receiver check without sudo. Compare the source file and position with the applied checkpoint. [The migration](production-replica.md) matched 248 rows across five tables. After login and logout the replica advanced from position 158 to 2526 in `prod-bin.000002`. Current numbers can be higher. Show [the receiver](../deploy/continuous/receiver.py).

### D12 · Hashed user passwords

“Registration saves a salted hash. Login checks the entered password against that hash.” Show `password_hash` and `password_verify` in [login.php.inc](../login.php.inc). On Server 2 run the [count-only audit](../tools/password_audit.php) from a checkout containing the current socket-aware version.

```bash
php tools/password_audit.php ~/git/applyweek-integration/config/private/database.ini
```

PHP recognized 9 of 16 Production values in the last audit. **Seven older formats remain unverified.** The audit cannot establish that those seven are plaintext. The accounts were left unchanged.

### D13 · Distributed logging

“Server 3 validates each event, then the other servers keep local copies.” Point to the [writer](../logging/writer.py) and [mirror](../logging/mirror.py). After a QA duplicate registration, allow two minutes. Compare `sudo sha256sum /var/log/applyweek/qa/events.jsonl` on all four machines. Use the [event-ID check](events.md) to show the same event in QA and zero matches in Dev and Production. The optional standby reader is separate.

### D14 · HTTPS

“TLS encrypts browser traffic. I check the site using the classroom certificate.” On the Mac run `~/git_codex/ApplyWeek-Check-HTTPS.command` to show the original site and shared entry by IP and name. On Server 1 show the HTTP 308 redirect and HTTPS 200 response. Verify against the [approved certificate](https.md) and stop if verification fails.

```bash
curl -q --noproxy '*' --resolve sample.test:80:127.0.0.1 -sS -o /dev/null -w 'HTTP %{http_code}\n' http://sample.test/login.php
curl -q --noproxy '*' --resolve sample.test:443:127.0.0.1 --cacert /etc/applyweek/site.crt -sS -o /dev/null -w 'HTTPS %{http_code}\n' https://sample.test/login.php
```

### D15 · Responsive website

“CSS changes the layout as the screen gets narrower.” Show the [720-pixel breakpoint](../sample/assets/style.css) and [planner styles](../sample/assets/planner.css). At 390, 768 and 1366 pixels, show the login panels, job cards, filters and My plan. Check long titles, navigation and horizontal scrolling.

## Three personal features

Use two separate QA profiles. The [planner](../planner.php.inc) gets each student's identity from the validated session.

| Feature | What to show | What to say |
| --- | --- | --- |
| P1 · Saved preferences | Save a career level and keywords on the [dashboard](../sample/dashboard.php). Sign back in and compare the second account. | “My choices follow my account. Editing them leaves the other student's choices alone.” |
| P2 · Weekly recommendations | In `matches` and `buildLists`, show the Monday boundary in New York. Pick a term from a job first collected this week. Change the term and compare results. | “I can choose a level alone. If I add keywords, at least one must match the title or agency. A selected level must also match. Decisions remove jobs from suggestions. Clearing both fields shows recent jobs.” |
| P3 · My plan and History | Save a job, mark it applied, then show [History](../sample/plan.php). Undo another dismissal. Check the second student's plan. | “This week's saves go in My plan. Older saves, applications and dismissals go in History. Marking a job applied records my decision. I still submit the application through NYC.” |
