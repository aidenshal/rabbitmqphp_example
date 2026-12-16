# ApplyWeek • Project showcase

15 common deliverables · 3 personal features · IT490

**Opening** — “ApplyWeek helps students find New York City jobs and decide which ones to apply for. I’ll show how a posting gets from the city’s public feed to a student’s screen, and how the system keeps each student’s decisions private.”

## Before recording

Follow the scenes in order or jump to an original deliverable ID. For the shorter first video, use **D01 → D04 → D05**. The three personal features are a separate appendix. Read the spoken lines in your own words and pause on each result before switching windows.

### Prepare your windows

1. Open a Mac Terminal tab and one tab per server. Make the text large. Run `hostname -s` in each server tab and give it a short name. Use the paths below to enter the reviewed checkout once per tab.
2. Open a browser on the private network. Keep a public tab for the Production site and separate profiles for two invented students in the private preview. Keep logins, passwords, cookies, INI files and real student records off camera.
3. Rehearse the longer tests first. Label each result **Production**, **QA** or **isolated lab**. The failure tests start their own temporary services. Leave live machines and services running.
4. Read each heading before copying commands. Use the specified host in a Bash shell on Ubuntu. Use a regular account for the lab commands. Only the explicitly marked read-only administrator commands use `sudo`.

**Mac · Operator**

```bash
cd ~/git_codex/ApplyWeek
```

**Servers 1, 2 and 3 · In each server tab**

```bash
cd ~/git/applyweek-rollout
```

**Server 4 · Collector**

```bash
cd ~/git/applyweek-collector-fix
```

### Follow one job

**Collection** — NYC Open Data → Server 4 collects jobs → Server 3 routes the message → Server 2 stores the result locally.

**Browsing** — Browser → Server 1 serves PHP → Server 3 routes a request → Server 2 checks the session and reads MySQL. The response returns through Servers 3 and 1.

**Private practice** — In a second Mac tab inside `~/git_codex/ApplyWeek`, run `bash deploy/demo.sh`. Wait for `READY` and open `http://127.0.0.1:8091/register.php`. This preview uses a temporary database, a separate cookie and the current NYC feed. Use invented credentials. Keep the terminal open and press Control-C there after rehearsal. Start a fresh preview if it times out after an hour.

**Live QA** — Use the existing QA tunnel at `http://127.0.0.1:8083/login.php` in a dedicated profile. If it is closed, run `ssh -N -L 127.0.0.1:8083:127.0.0.1:8083 aiden_shal@192.168.64.7` in another Mac tab and leave it open. Use a designated QA account. Separate browser profiles prevent cookies crossing between ports.

### Deployment evidence • December 16, 2026

This is a dated observation. Verify the release before recording. A successful rehearsal only establishes the behavior of the temporary test system.

- Dev, QA and Production used the same 1.0.12 web archive. The three collectors each reported 20 saved or updated postings. The owner checked Jobs, My plan and logout through the HTTPS gateway.
- D09 uses three environments on four shared hosts. D10 runs two Apache origins on Server 1. D11 runs a read-only MySQL copy on Server 2. Both database processes share the same host. Broker takeover and database writer changes were tested with temporary services. Production still depends on one gateway and one RabbitMQ host. The spare passed a restart and a five-table comparison. Its checkpoint advanced from 2244408 to 2245785 after a login and logout. The position is an overall change marker and identifies no individual.
- D12 recognized 5 of 5 Dev, 5 of 5 QA and 9 of 16 Production password formats. Seven older Production records still need private review. Their credentials and sessions were left unchanged by the audit. An unknown format alone cannot establish plaintext storage.
- The four firewalls reported active with default-deny incoming policy and MySQL reject rules. Servers 1–3 had broad SSH allowances in UFW. Servers 1 and 2 ran about 31 minutes slow during the follow-up. Use event IDs when following logs across hosts.

### Preflight

**Mac · From the reviewed checkout**

```bash
bash deploy/operate.sh verify 1.0.12
open ../ApplyWeek-Release.html
```

Use the current approved version if it changed. The script checks the matching review revisions, services, installed package records and public pages. It creates private reports. If it stops, check the indicated host before recording. Keep the private certificate key on Server 1. The Mac needs only the verified public copy at `~/git_codex/ApplyWeek-site.crt`.

## D07 · systemd services and timers

### Show on screen

**All four servers · Read-only check**

```bash
hostname -s
python3 -IB deploy/hosts/role_check.py
```

Run once per machine from its reviewed checkout. Read each line and point to the most recent successful job. On Server 2 look for the Production replica. On Server 3 show the three writers. The other three machines should each report three local log copies.

**Server 2 · Worker**

```bash
systemctl show applyweek-backend.service -p ActiveState -p SubState -p WorkingDirectory -p Restart --no-pager
systemctl is-enabled applyweek-backend.service
```

Point to `active`, `running`, the restart policy and the boot setting. The worker needs to keep listening after an SSH session ends. The base file says Restart=on-failure. The installed 50-applyweek.conf override selects the versioned worker directory and sets Restart=always.

**Server 4 · Collector**

```bash
systemctl list-timers --all --full --no-pager 'applyweek-collector*'
systemctl cat applyweek-collector.timer --no-pager
systemctl show applyweek-collector.service -p Type -p Result -p ExecMainStatus
```

Point out the next run and `OnCalendar`. The Production schedule uses noon New York time. Dev and QA follow at 12:10 and 12:20. Check the actual import in D04. A one-time service may be inactive between runs.

### Say

“The backend waits for messages all day, so systemd keeps it running and can restart it after a failure. The collector only needs to work at certain times. Its timer starts a short job, then the job exits. That’s why I check the schedule and its last result separately.”

### In plain English

One program stays on duty. The other wakes up on a schedule.

### Code to point to

- [`deploy/hosts/worker.sh`](../deploy/hosts/worker.sh) — Installs the override that supplies the current working directory and restart setting.
- [`deploy/hosts/role_check.py`](../deploy/hosts/role_check.py) — Checks running processes and the latest completed timer results without displaying secrets.
- [`systemd/applyweek-backend.service`](../systemd/applyweek-backend.service) — `ExecStart` and `Restart=on-failure`.
- [`systemd/applyweek-collector.timer`](../systemd/applyweek-collector.timer) — `OnCalendar` and `Persistent=true`.
- [`systemd/applyweek-collector.service`](../systemd/applyweek-collector.service) — `Type=oneshot`. An installed override can change the executable path. Use `systemctl cat` for the effective unit.

## D08 · Deployment system, version control and rollback

### Show on screen

**Mac · Git history**

```bash
git --no-pager log -5 --oneline review/applyweek
open ../ApplyWeek-Release.html
```

Show the branch and a commit. On the refreshed report, point to Build, QA approval, Production and the archive digest. The current Git tip may include tools added after the release was built.

**Server 1 · Published records**

```bash
cat /srv/applyweek/prod/published/current/SOURCE_COMMIT
cat ~/applyweek-deploy/qa/last-good /srv/applyweek/prod/published/last-installed
readlink -f /srv/applyweek/prod/published/current
readlink -f /srv/applyweek/prod/published/previous
```

Compare the two version and SHA-256 lines. Show the active and previous directories. If the lines differ, describe the two actual versions. A newer QA build can be waiting for approval or deployment.

**Mac · Isolated release test**

```bash
python3 -B tests/release_test.py -v
```

Point to `test_rejection_and_corruption`, `test_approve_promote_and_return_to_legacy` and the final result. This test builds temporary releases. It leaves the live site alone.

### Say

“Git identifies which code I started with. The checksum identifies the exact package I tested. The QA installer checks the files before it switches over. Once that version passes and gets approved, Production can use those same bytes. The previous website stays available in case I need to go back. A website rollback leaves database changes in place.”

### In plain English

Test one package, ship that copy and keep the previous website ready.

### Code to point to

- [`deploy/release.py`](../deploy/release.py) — `build()`, `request()`, `install()`, `review()` and `production()`.
- [`systemd/applyweek-qa-install.path`](../systemd/applyweek-qa-install.path) — `PathExists` triggers the QA installer.
- [`tests/release_test.py`](../tests/release_test.py) — `Releases.test_approve_promote_and_return_to_legacy()`.

## D09 · Production, QA and Dev environments

### Show on screen

**Server 1 · Separate web targets**

```bash
curl -q --noproxy '*' -fsS http://127.0.0.1:8085/version.txt
curl -q --noproxy '*' -fsS http://127.0.0.1:8083/version.txt
curl -q --noproxy '*' --cacert /etc/applyweek/site.crt -fsS https://100.86.240.7/version.txt
```

Explain that the command order is Dev, QA, Production. The same version can serve different data. Version numbers alone cannot prove separation.

**Server 2 · Separate database targets**

```bash
php tools/planner_access.php dev
php tools/planner_access.php qa
php tools/planner_access.php prod
```

**Server 3 · Separate RabbitMQ namespaces**

```bash
sudo rabbitmqctl -q list_vhosts name | grep -Ex 'applyweek_dev|applyweek_qa|testhost'
```

Dev and QA use `applyweek_dev` and `applyweek_qa` for both their database and broker namespace. Production pairs `testhost` with the `login` database. Show each environment’s two ready tables.

**QA browser · Prepare the logging example**

With a designated QA test account, repeat a registration using that same username and email once. Show the duplicate warning. This creates a QA error event. Leave time for the log copies to update before D13. If the QA account is unavailable, use an existing duplicate event and describe it as historical.

### Say

“I can run the same release in three places. Dev is where I try changes, QA is where I check them, and Production is the site people use. Each environment has separate settings, database tables and message queues. I’ll follow the QA duplicate event in the logging section to show where it ended up.”

### In plain English

A test in QA should leave evidence in QA. Sharing a physical machine still means a machine failure could affect several environments.

### Code to point to

- [`tools/planner_access.php`](../tools/planner_access.php) — `$targets` and the schema check. The default mode reports table readiness.
- [`datasource/collector_config.php`](../datasource/collector_config.php) — `collectorOptions()` checks the chosen virtual host.
- [`logging/events.php`](../logging/events.php) — `applyweekEvent()` maps a virtual host to its own log.

## D10 · Production hot standby

### Show on screen

**Server 1 · Live web route**

```bash
systemctl is-active apache2 applyweek-origin@9101 applyweek-origin@9102 applyweek-router
cat /run/applyweek-route-map/routes
curl -q --noproxy '*' --cacert /etc/applyweek/site.crt -fsS -D - -o /dev/null https://100.86.240.7/login.php | grep -Ei '^HTTP|^X-ApplyWeek-Origin:'
```

Show the selected role. `one` means 9101 and `two` means 9102. The response header identifies which process served this request. These read-only checks show the active route.

**Server 1 · Isolated failure rehearsals**

```bash
python3 -B tests/pair_lab.py
python3 -B tests/broker_pair_lab.py --run
```

Run as a regular user. Say “isolated lab” before starting. Show the same URL switching in both directions and the returning partner staying on standby. The second exercise uses two temporary broker and worker pairs. It pauses new reads when neither pair answers. Never stop the live services for this demonstration.

### Say

“Both web processes are already running. The monitor checks the login page every three seconds. After two failed checks, it can direct new requests to the healthy partner. I’m demonstrating the switch on temporary processes so the class site stays available. This covers one process failing. Losing Server 1 would take down both web processes. Database takeover and the second broker are separate lab demonstrations.”

### In plain English

A backup process can answer the next request. A request already in progress can still fail, and a separate broker test cannot recover queued messages.

### Code to point to

- [`docs/production-replica.md`](production-replica.md) — What the live read-only copy protects and what still depends on Server 2.
- [`ha/web_monitor.py`](../ha/web_monitor.py) — `healthy()`, `Monitor.poll()` and `run()`.
- [`ha/web-routing.conf`](../ha/web-routing.conf) — `RewriteMap` reads the current role.
- [`tests/broker_pair_lab.py`](../tests/broker_pair_lab.py) — `Router.choose()` and `exercise()`.

## D11 · Database replication between the Production primary and hot standby

### Show on screen

**Server 2 · Live Production copy**

```bash
systemctl is-active mysql applyweek-hsb applyweek-hsb-check.timer
python3 -IB deploy/hosts/role_check.py
journalctl -b -u applyweek-hsb-check.service -n 20 --no-pager -o cat | grep '^PASS ' | tail -2
```

Show the replica result and the checkpoint. I/O receives events and SQL applies them. The second instance has no Dev or QA schema. The primary has a shared binary log, so its local relay can temporarily contain events from other environments before filtering. Both databases stay on Server 2.

**Server 2 · Optional read-only comparison**

```bash
sudo /usr/bin/python3 -IB /etc/applyweek-hsb/production_copy.py --compare
```

Enter the sudo password off camera. Confirm the five tables match, both threads are running and the copy has caught up. The comparison prints no account values. Use a quiet moment for this check.

**Server 2 · Isolated MySQL lab**

```bash
python3 -IB tests/production_copy_lab.py --run
python3 -B ha/replica_lab.py --run
```

Run one at a time as a regular account. The first test checks separate schemas, write rejection and catch-up after a restart. The second starts two private MySQL 8.4 instances and demonstrates takeover. The `login` schema represents Production inside the lab. No live database changes roles.

1. Show `signup-and-save` on A. Alex saves job 101. The exercise checks that the simulated Production rows copy to B and the Dev and QA examples stay local.
2. Show `resume-and-apply` on B. The previous writer is read-only before B accepts updates. Alex’s existing session still works and Sam’s list stays private.
3. Show `check-history-and-logout` and the read-only rejoin result. The test stops B, checks the last confirmed transaction, lets A take over and verifies the returning partner has the logout and updated decisions. Wait for cleanup.

### Say

“On Server 2 the primary writes a change log. The read-only copy receives that log and applies the Production tables. The health check waits for it to reach a known position. Next I use practice data to show a writer switch. The test checks that the old writer has stopped accepting changes and that the copy has caught up. Alex keeps the saved job through the switch.”

### In plain English

The primary writes and the spare follows. Both copies would go offline if Server 2 lost power.

### Code to point to

- [`ha/production_copy.py`](../ha/production_copy.py) — The seed_spare and verify functions set up copying and check the source, filters, checkpoint and table data.
- [`deploy/db/standby.conf`](../deploy/db/standby.conf) — Selects the login schema, restricts writes and disables TCP listeners on the copy.
- [`tests/production_copy_lab.py`](../tests/production_copy_lab.py) — Shows how the receiver handles separate schemas, restart and later writes.
- [`ha/replica_lab.py`](../ha/replica_lab.py) — `Node.follow()`, `switch_writer()`, `verify()` and `LabWatchdog.poll()`.
- [`ha/replica_student.php`](../ha/replica_student.php) — `decide()` and the student workflow.
- [`docs/standby.md`](standby.md) — additional requirements before an independent host switch.

## D12 · Hashed passwords in the database

### Show on screen

**Server 2 · Registration and login code**

```bash
grep -nE 'password_hash\(|password_verify\(|PASSWORD_DEFAULT' login.php.inc
php tools/password_audit.php ~/git/applyweek-integration/config/private/database.ini
```

Point to the creation and comparison calls. Show only the aggregate results. `recognized` means PHP identified the format. `review` indicates an unknown format. `missing` counts empty values. The locked count tracks disabled records. Add recognized, review, missing and locked to get the total. Keep raw account records, hashes and database settings private.

**Private preview · Student account**

Register an invented student in the disposable preview. Try one incorrect password and then the correct password. Log out when done. Use another invented student for D06. An application login demonstrates behavior, while the audit summarizes how the stored formats look.

### Say

“The registration code uses PHP’s password hashing function. PHP includes a random salt, so two students choosing the same password can have different stored hashes. Login checks the submitted password against the saved hash. The audit recognized all five accounts in Dev, all five in QA and nine of sixteen in Production. Seven older records have unknown formats. I cannot certify those seven, and I left them unchanged.”

### In plain English

The application can check a new student’s password without storing a readable copy. An unfamiliar older format needs separate review.

### Code to point to

- [`docs/password-maintenance.md`](password-maintenance.md) — Private review procedure and synthetic recovery tests. Leave real credentials alone during the demo.
- [`login.php.inc`](../login.php.inc) — `loginDB::registerUser()` calls `password_hash()`. `validateLogin()` calls `password_verify()`.
- [`tools/password_audit.php`](../tools/password_audit.php) — `password_get_info()` and `password_needs_rehash()`.

## D13 · Decentralized log copies

### Show on screen

**Server 3 · Identify the QA event**

```bash
sudo grep 'registration_duplicate' /var/log/applyweek/qa/events.jsonl | tail -n 1 | python3 -m json.tool
```

Find the `event_id` for the QA duplicate from D09, the environment and the source host. Check the time received before claiming it is the new event. If another event arrived, repeat the check with the intended ID. Earlier records can lack an ID.

**All four servers · Compare the same event**

```bash
read -r -p 'QA event ID: ' event
```

Paste only the 32-character ID at the prompt. Press Enter, then run the next block.

```bash
if [[ $event =~ ^[a-f0-9]{32}$ ]]; then
  sudo grep -Fc -- "$event" /var/log/applyweek/{dev,qa,prod}/events.jsonl
fi
sudo sha256sum /var/log/applyweek/qa/events.jsonl
```

Expect a QA match and zero Dev and Production matches for that ID. Compare the full QA checksums across machines after the logs settle. If a copy is behind, allow about two minutes and try the read-only checks again.

### Say

“Server 2 labels an error and gives it an ID. Server 3 validates the event, saves it and periodically publishes a copy. The other three machines each have a queue for their own copy. The ID lets me trace one error, and the checksum lets me compare the entire QA file. Collection is centralized, and the stored copies are distributed.”

### In plain English

Find the same error on four machines and show that it stayed in the right environment. Four matching files still depend on the publisher for new updates.

### Code to point to

- [`logging/events.php`](../logging/events.php) — `applyweekEvent()` creates the event ID.
- [`logging/writer.py`](../logging/writer.py) — `normalize()` and `record()` validate and acknowledge delivery.
- [`logging/snapshot.php`](../logging/snapshot.php) — `applyweek.snapshots` distributes each snapshot.
- [`logging/mirror.py`](../logging/mirror.py) — `save_copy()` checks the file before replacing the previous copy.

## D14 · SSL and HTTPS with a self-signed certificate

### Show on screen

**Mac · Public certificate and HTTPS**

```bash
openssl x509 -in ../ApplyWeek-site.crt -noout -subject -issuer -dates -fingerprint -sha256
curl -q --noproxy '*' -sS -o /dev/null -w 'HTTP %{http_code} %{redirect_url}\n' http://100.86.240.7/login.php
curl -q --noproxy '*' --cacert ../ApplyWeek-site.crt -fsS -o /dev/null -w 'HTTPS %{http_code}\n' https://100.86.240.7/login.php
```

**Server 1 · Compare the public fingerprint**

```bash
openssl x509 -in /etc/applyweek/site.crt -noout -fingerprint -sha256
```

Compare the two SHA-256 fingerprints and certificate dates. Expect HTTP 308 to the HTTPS address, then HTTPS 200. If certificate validation fails, stop and check the certificate, name, date and clock privately. Leave verification enabled.

### Say

“The browser reaches Apache over HTTPS. Modern HTTPS uses TLS to encrypt the connection. I’m using a self-signed certificate for this class project, so I compare the public certificate with the one on the server. The second request explicitly trusts that copy. A browser that hasn’t been configured to trust it may still warn.”

### In plain English

The site encrypts traffic. For this demonstration I verify the server’s identity with a known certificate instead of relying on a public certificate authority.

### Code to point to

- [`deploy/https/applyweek.conf`](../deploy/https/applyweek.conf) — `Redirect 308`, `SSLEngine` and `SSLProtocol`.
- [`deploy/https/certificate.sh`](../deploy/https/certificate.sh) — `openssl req -x509` and `subjectAltName`. Read the file only.

## D15 · Responsive website

### Show on screen

**Mac · CSS in the reviewed checkout**

```bash
grep -nE '@media|grid-template-columns' sample/assets/style.css sample/assets/planner.css
```

**Chrome · Same page at different sizes**

1. Open the private preview in Chrome. Press Command + Option + I and then Command + Shift + M. Select Responsive in the device toolbar.
2. Compare the login card at 721 and 720 pixels. The two columns should stack at 720. Check the registration form at 390 pixels.
3. With a preview student signed in, open Browse jobs at 1366, 768 and 390 pixels. Show the cards and controls moving into fewer columns. Search a job ID, open Job details, then clear the filters.
4. Check the dashboard, My plan and History. Scroll down, check long titles and confirm that the page stays inside the viewport. Keep cookies and saved passwords out of DevTools.

### Say

“On desktop I have room for side-by-side content. As I narrow the window, CSS Grid and media queries change the layout. Here the login card stacks at 720 pixels. On the jobs page the cards and filters have their own breakpoints. I can still use the same search and read the details on a phone.”

### In plain English

The page rearranges itself so the controls still fit on a small screen.

### Code to point to

- [`sample/assets/style.css`](../sample/assets/style.css) — `.auth` and `@media (max-width: 720px)`.
- [`sample/assets/planner.css`](../sample/assets/planner.css) — `.filters`, `.listings` and `.dashboard`.
- [`sample/jobs.php`](../sample/jobs.php) — `filterJobs()` handles searches at all screen sizes.

## D01 · Functional website and web server

### Show on screen

**Server 1 · Apache**

```bash
hostname -s
systemctl is-active apache2
systemctl is-enabled apache2
curl -q --noproxy '*' --cacert /etc/applyweek/site.crt -fsS https://100.86.240.7/version.txt
```

Show the host name, `active`, `enabled` and the version actually served. The first two checks answer different questions about the running service and startup after reboot.

**Mac · Browser request**

```bash
curl -q --noproxy '*' --cacert ../ApplyWeek-site.crt -fsS -o /dev/null -w 'Login page HTTP %{http_code}\n' https://100.86.240.7/login.php
```

Show a 200 response, then open `https://100.86.240.7/login.php` in a trusted browser. Click Register here, show the form and return through Log in. A separate already signed-in demonstration account can show a populated Browse jobs page without filming the sign-in process.

### Say

“Apache runs on the first server. The terminal shows it’s active now and configured to start at boot. From my Mac I can request an actual page, follow the registration link and come back. PHP builds the page that the browser receives. The populated jobs page also shows information returned by the application.”

### In plain English

I check both ends. The server is running and another computer can use the pages.

### Code to point to

- [`deploy/pair/origin.conf`](../deploy/pair/origin.conf) — The HTTPS gateway forwards to the active Apache process. Both processes serve the current release.
- [`deploy/https/applyweek.conf`](../deploy/https/applyweek.conf) — `DocumentRoot` points at the selected release.
- [`sample/login.php`](../sample/login.php) and [`sample/register.php`](../sample/register.php) — shared header and page links.
- [`sample/planner.php`](../sample/planner.php) — `loadPlanner()` gets data and `jobCard()` renders a posting.

## D02 · Secured database with local access only

### Show on screen

**Server 2 · Database and worker**

```bash
hostname -s
systemctl is-active mysql applyweek-backend
ss -ltn '( sport = :3306 or sport = :33060 )'
php tools/planner_access.php prod
```

Read the **Local Address** column. For local-only TCP listeners expect `127.0.0.1` or `[::1]`. A disabled extra port may have no row. A wildcard in the peer column is a different field. If the local listener is a wildcard or another interface, pause before claiming local-only access. Show the two planner tables as ready.

**Server 2 · Firewall rule evidence**

```bash
sudo ufw status verbose | grep -E '^(Status|Default|3306/tcp|33060/tcp)'
```

Point to inbound rejection on the MySQL ports. Compare this with the local address and the working application account. In the December 16 test, Servers 1, 3 and 4 each tried both database ports on Server 2 over Tailscale. All six connections were refused. The read-only copy uses a separate private socket.

### Say

“The application worker and MySQL run together on Server 2. I’m reading the local address here because that tells me where the database accepts connections. The worker checks its permissions through a local connection. The other application machines send requests through RabbitMQ, so they don’t need a direct MySQL connection.”

### In plain English

The database is local to its worker. The website asks the worker for the information it needs.

### Code to point to

- [`login.php.inc`](../login.php.inc) — `loginDB::__construct()` creates the local MySQL connection.
- [`tools/planner_access.php`](../tools/planner_access.php) — checks schema and local account privileges without dumping records.

## D03 · Inter-system communication through a queue

### Show on screen

**Server 3 · QA queue**

```bash
sudo rabbitmqctl -q list_queues -p applyweek_qa name messages consumers
```

Point out `testQueue` and its consumer. The separate `applyweek.errors` queue carries error events. A message count of zero can mean there is no backlog.

**Server 1 · Request and reply**

```bash
php tools/readiness.php qa
grep -nE 'send_request|reply_to|correlation_id' rabbitMQLib.inc
```

Show the QA planner readiness response, then identify `reply_to` and `correlation_id` in the code. This request needs a real worker reply and checks that the planner is ready and jobs exist. A missing import can leave the queue healthy while the data check fails.

### Say

“Server 1 sends a small request through the QA queue on Server 3. The worker on Server 2 reads the request and checks its local database. The reply address tells it where to send the answer. The correlation ID tells the caller which request that answer belongs to. The readiness result shows the full round trip.”

### In plain English

The queue carries the question, and an ID pairs it with the right answer.

### Code to point to

- [`rabbitMQLib.inc`](../rabbitMQLib.inc) — `send_request()`, `process_message()` and `process_response()`.
- [`testRabbitMQServer.php`](../testRabbitMQServer.php) — `dispatchRequest()` handles `planner_ready`.
- [`login.php.inc`](../login.php.inc) — `plannerReady()` checks the schema and whether jobs exist.

## D04 · Data collection through code

### Show on screen

**Server 4 · Scheduled collector and source**

```bash
hostname -s
systemctl list-timers --all --full --no-pager 'applyweek-collector*'
collector=$(systemctl show applyweek-collector.service -p WorkingDirectory --value)
sed -n '18,24p;53,71p' "${collector:?}/datasource/collect_jobs.php"
```

Point to the city’s API endpoint, the external Student and Entry-Level filter, the limit of 20 and `json_decode()`. The service runs its installed copy with --prod. Its timer schedules the script. You can also run a preview on demand.

**Server 4 · Live preview and previous import**

```bash
collector=$(systemctl show applyweek-collector.service -p WorkingDirectory --value)
php "${collector:?}/datasource/collect_jobs.php" --preview
journalctl -u applyweek-collector.service -n 12 --no-pager -o cat
```

Keep `--preview` on the command. It requests city data, prints a count and up to three ID and title examples, then exits before contacting RabbitMQ. In the journal find a batch that ends with `Saved/updated` and use an ID printed in that batch. If the city feed is unavailable, label the journal as a previous run and retry the preview later.

**Production browser · Match the ID**

Refresh Browse jobs. Clear any filters, enter only the number in **Job title, agency or ID**, click **Search jobs** and expand **Job details**. Point out its title and ID. Search covers the latest 50 cards. If the feed changed, try another ID from the last confirmed import.

### Say

“Server 4 asks NYC Open Data for up to twenty recent student and entry-level openings. This preview shows the city’s response. Here’s the earlier import where the worker confirmed how many it saved or updated. The website shows that same city job ID. Using that ID again lets us update a posting without creating another copy.”

### In plain English

The preview proves the city answered. The import confirmation and matching listing show how a job reached the site.

### Code to point to

- [`datasource/collect_jobs.php`](../datasource/collect_jobs.php) — `http_build_query()`, `json_decode()` and the `import_jobs` request.
- [`datasource/collector_config.php`](../datasource/collector_config.php) — `collectorOptions()` selects the preview.
- [`login.php.inc`](../login.php.inc) — `importJobs()` stores updates by city job ID.

## D05 · Firewalls and explicit rejection rules

### Show on screen

**All four servers · Repeat in each terminal**

```bash
hostname -s
sudo ufw status verbose | awk '/^(Status|Default)/ {print} /^[0-9]+\/tcp/ {sub(/[[:space:]]+IN[[:space:]].*/, " IN"); print}'
```

Read the host name first. Find `Status: active` and the default incoming policy. Highlight `REJECT IN` for TCP 3306 and 33060. Compare the website’s HTTP rule, the broker’s Tailscale rules and the collector’s SSH rule. The command hides the ordinary source column. Review the full unfiltered output privately before filming.

**Server 2 · Local comparison**

```bash
ss -ltn 'sport = :3306'
```

If the local address is loopback, show why the worker can still use MySQL on its own machine. Keep firewall changes out of the recording. A displayed rule describes policy and does not establish every connection’s outcome.

### Say

“I’m checking the firewall on each machine because the roles are different. The default policy denies incoming traffic unless there’s an applicable allowance. These MySQL rules explicitly reject incoming connections on two ports. Server 2 can still use its own local database. The broker has different rules because it handles messages from the application.”

### In plain English

An allowed connection has permission to get through this firewall. A rejection rule actively refuses matching traffic.

### Code to point to

- The actual rules live in each host’s UFW configuration. Use `sudo ufw status verbose` privately to see all sources and interfaces.
- [`deploy/hosts/verify.sh`](../deploy/hosts/verify.sh) — `active ufw` checks the service. The live rule listing supplies the policy evidence.

## D06 · Authentication, sessions and logout

### Show on screen

**Private preview · Browser**

1. Use a fresh invented student. Open Register here and complete the form off camera. Repeating the same details should trigger the duplicate warning. Make one wrong-password attempt, then sign in correctly.
2. Show the correct student on Dashboard. Go to Browse jobs and My plan without entering credentials again.
3. Click Log out. Request `/dashboard.php`, `/jobs.php` and `/plan.php` again on the same preview address. Confirm each returns to login. Use fresh navigation instead of a browser Back screenshot.

**Mac · Source without account data**

```bash
grep -nE 'random_bytes|token_hash|expires_at|revoked_at' login.php.inc
grep -nE 'httponly|samesite|secure' sample/login.php
```

Point to the expiration and revocation checks. The preview uses an isolated cookie. The live HTTPS site enables the Secure flag when PHP sees HTTPS. Keep real cookie values off camera.

### Say

“After checking the password, the backend creates a random session token. The browser keeps the token in a cookie and the database keeps its hash. Each protected request checks that the session still exists, hasn’t expired and hasn’t been revoked. Logging out revokes it and clears the cookie. That’s why opening a private page again takes me to login.”

### In plain English

Signing in starts a temporary session. Signing out ends it, even if I know the private page’s address.

### Code to point to

- [`login.php.inc`](../login.php.inc) — `validateLogin()`, `validateSession()` and `logoutSession()`.
- [`sample/login.php`](../sample/login.php) — `setcookie()` and the session expiration.
- [`sample/logout.php`](../sample/logout.php) — the POST check, `hash_equals()` and logout request.

## P1 · Remember a student’s job preferences

### Show on screen

**Private preview · Two profiles**

1. Use a regular browser profile for one invented student and a separate guest profile for another. Two private tabs in one profile can share a session.
2. On registration open **Set job preferences (optional)**. Choose a career level that appears in the preview. On Dashboard, change the keywords to a word from a current agency and click **Save preferences**.
3. Sign out, return as that student and show the saved fields. Switch profiles and verify the other student’s preferences stayed unchanged.

**Mac · Implementation**

```bash
grep -nE 'savePreferences|applyweek_preferences' planner.php.inc
```

### Say

“Students can choose a career level and keywords when they join or later. The worker gets the student ID from the validated session and stores the preferences under that ID. When I sign back in, I see my choices again. Changing one account doesn’t change the other student’s settings.”

### In plain English

My account remembers what I want to find.

### Code to point to

- [`sample/dashboard.php`](../sample/dashboard.php) — `save_preferences` form.
- [`planner.php.inc`](../planner.php.inc) — `cleanPreferences()` and `savePreferences()`.
- [`sql/002_planner.sql`](../sql/002_planner.sql) — `user_id` is the preferences primary key.

## P2 · Weekly job recommendations

### Show on screen

**Private preview · Dashboard**

1. Pick a job title from Browse jobs before making a decision about it. In Job preferences select the corresponding career level and enter one distinctive word from that title. Save and locate the listing under **This week’s matches**.
2. Keep the level but switch the keyword to an unrelated term. Save, show the change, then restore the matching word. Blank keywords with a selected level allow all eligible jobs at that level.
3. If the week has no new listings, show the empty message, then use a fresh disposable preview or the offline test below. Older migrated rows use the prior collection time as an estimate.

**Mac · Offline matching test**

```bash
php tests/planner.php
```

### Say

“ApplyWeek counts the week from Monday at midnight in New York. It looks at when we first collected a posting, so refreshing yesterday’s data doesn’t make the same job new again. A selected career level must match. Any one of the comma-separated keywords can match a title or agency. Jobs I’ve already acted on leave my suggestions.”

### In plain English

The same city listings can produce a different shortlist for each student.

### Code to point to

- [`planner.php.inc`](../planner.php.inc) — `monday()`, `matches()` and `buildLists()`.
- [`tests/planner.php`](../tests/planner.php) — week boundaries, keywords and personal decisions.

## P3 · A private plan and application history

### Show on screen

**Private preview · Student A, then student B**

1. For student A, open a recommendation’s **Job details** and note its city ID. Choose **Save for this week**. Open **My plan → Saved this week**.
2. Click **Mark applied**, open **History** and show the same job ID with its new state. Explain that this records the student’s decision. The real application goes through NYC.
3. Dismiss another listing and select **Undo dismissal** in History. Check student B’s plan to show that the first student’s decisions are private.

**Mac · Data model**

```bash
grep -nE 'PRIMARY KEY|week_start|status ENUM' sql/002_planner.sql
```

### Say

“The database keeps one current decision for each student and job ID. This week’s saves go into My plan. Applied jobs, dismissals and earlier weeks’ saves appear in History. Here I can change a status for one student and show that another student’s plan hasn’t changed.”

### In plain English

Students can track their next steps without changing each other’s lists. History shows the latest decision for each job.

### Code to point to

- [`planner.php.inc`](../planner.php.inc) — `setJobStatus()` and `buildLists()`.
- [`sample/plan.php`](../sample/plan.php) — Saved this week and History.
- [`sample/planner.php`](../sample/planner.php) — `jobCard()` renders the action buttons.
- [`sql/002_planner.sql`](../sql/002_planner.sql) — the combined student and job key.

## Closing

**Say** — “I followed one city job from the public feed to a student’s screen. The servers divide that work, and each student gets a private plan. I used the live site to show normal requests and temporary systems to demonstrate what happens during failures.”

**Finish** — Sign out of any real account. End the disposable preview with Control-C in its Mac Terminal tab. If you opened a dedicated QA tunnel for this recording, close only that tunnel’s tab. Leave the project services running.
