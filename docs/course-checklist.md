# ApplyWeek review and demo guide

For the installed version and activation steps see [the rollout guide](operations.md). A test result proves only the environment that ran it.

## What to show first

Use two private browser profiles. In a test environment with fresh postings, register one student interested in Entry-Level network jobs and another interested in Student design jobs. The reproducible lab uses exactly those examples. For a live demo choose terms that appear in that week's imported titles or agencies.

1. Open **Set job preferences** during signup. Show that a later login remembers the choices and that the dashboard can change them. The backend uses the verified session to select the student. In plain English, the account decides whose plan you see.
2. Show both dashboards using the same set of city jobs. Matches use the selected career level and any comma-separated keyword or phrase in a title or agency. With no preferences the dashboard shows recent jobs. New arrivals are counted from Monday midnight in New York. Matches are calculated when the page loads. In plain English, two people can see different opportunities without maintaining two job databases.
3. Save a listing, open **My plan**, mark it applied and open **History**. Dismiss another job and undo it. Import the same batch again. The city ID identifies a job even when details change. In plain English, a refresh will not put an applied job back in the suggestions. Marking it applied records the student's decision. It does not submit an application to NYC.

The history shows the latest decision per student and job. Prior weekly saves move to history. Originally the database kept only the most recent collection time, so the migration uses it to estimate the first arrival of older rows. New rows keep their true first collection time.

## Six earlier common items

These numbers follow the project issue list. The course recording lists nine more for the final. That gives 15 common items and three proposal features. Extra-credit tasks are excluded. Status describes evidence, not a predicted grade.

| ID | Concept in simple terms | What to show and what remains |
|---|---|---|
| D01 | Apache serves the website. | The existing Production site reported 1.0.10. Show Apache active and request the version and login page. |
| D02 | Only the backend talks to its local MySQL database. | Server 2 listened on loopback for MySQL. Show the listener address and the worker's local connection. Keep settings private. |
| D03 | RabbitMQ passes requests between programs. | The full-stack lab delivered imports, account requests and job actions through a private broker. Show one working request and its matching response. |
| D04 | Server 4 collects city jobs on a timer. | The live preview fetched 20. Production has a noon timer. The Dev and QA settings and timers still need installation. |
| D05 | Firewall rules restrict traffic between roles. | UFW was active on all four machines. Detailed rules require local administrator access. Verify allowed and rejected routes before claiming full coverage. |
| D06 | A login creates a session that can be revoked. | In the lab an incorrect password failed, valid accounts worked and all three private pages redirected after logout. Repeat on the approved release. |

## Nine final common items

See RestOfDeliverables2.mov at 11:12–11:48 for the slide and count. RestOfDeliverables1.mov at 00:20 shows the cluster diagram.

| ID | Concept in simple terms | Evidence and outstanding work |
|---|---|---|
| D07 | systemd manages programs and schedules. | Existing web, backend, broker, logging and collector services were checked. New timers and router units are staged. Check enabled status and restarts after installation. |
| D08 | Test one package, promote its exact bytes and keep a way back. | QA 1.0.11 is approved. Production reports 1.0.10. Automated release tests exercised promotion, rejection and rollback. Show a live, approved cycle after review. |
| D09 | A test should never write into Production. | Separate sites, vhosts, databases and logs exist on shared machines. New collector targets need credentials. Sharing hardware leaves a gap against the separate cluster diagram. |
| D10 | A running partner takes over after a failure. | Same-URL web switching and database process recovery passed in isolated labs. There is no independent live standby pair or broker takeover. See [standby](standby.md). |
| D11 | A second database receives Production changes only. | Two temporary MySQL instances exchanged roles. Only login markers crossed. Dev and QA markers stayed local. Production replication has not been configured. |
| D12 | Passwords are checked with one-way hashes. | The audit recognized 3 of 3 Dev, 3 of 3 QA and 9 of 16 Production values. Seven Production records need review. See [rollout](planner-rollout.md). |
| D13 | The same error should be identifiable on multiple hosts. | Central logging exists. New event IDs passed through a real test broker. Mirroring passed in temporary folders. Configure and verify the four real copies. |
| D14 | HTTPS protects the browser connection. | An isolated Apache passed certificate, redirect and PHP checks. The live site still uses HTTP. Install the reviewed certificate and site configuration separately. |
| D15 | One website adjusts to different screen sizes. | Test the same account on a phone and a desktop. Six pages fit at 320, 390, 720, 768, 1024 and 1366 pixels in Chrome with sample listings. |

## Repeat the rehearsals

Use an ordinary, non-root account from the repository root. Tests create temporary folders. Allow time for services to start. The server labs need the Ubuntu packages present on the machines used for the checks.

| Command | What it checks |
|---|---|
| `bash tests/check.sh` | PHP syntax, date boundaries, page behavior, collector failures, environment isolation, logging and release rollback. Requires Bash, Git, PHP 8.1+ and Python 3.9+. |
| `python3 -B tests/stack_lab.py --run` on Server 1 | Starts its own loopback RabbitMQ, PHP worker, site and private MySQL instance. Runs two fixture imports and two students through the actual pages. Uses PHP AMQP and mysqli, Erlang, RabbitMQ and MySQL. |
| `python3 -B tests/https_lab.py` on Server 1 | A temporary TLS gateway and two local web processes. Tests redirects, PHP, same-URL takeover and recovery. |
| `python3 -B ha/replica_lab.py --run` on Server 2 | Native replication, exclusions, a controlled role switch, active process loss and read-only recovery. Requires Ubuntu MySQL 8.4. |
| `php datasource/collect_jobs.php --preview` on Server 4 | Reads the public NYC feed and stops before contacting RabbitMQ. |

These are separate exercises. The --run test uses two invented listings. Run `python3 -B tests/stack_lab.py --city` for two actual NYC requests, two accounts and an isolated end-to-end check. Run `python3 -B tests/snapshot_lab.py --run` for nine private broker copies and `python3 -B tests/pair_lab.py` for two real Apache origins on one host. All three commands run on Server 1. Keep passwords, cookies, INI contents and real student data off-screen when recording.
