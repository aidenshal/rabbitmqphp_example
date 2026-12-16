# Releasing the ApplyWeek frontend

Use [the operator guide](operations.md) for the installed four-host setup. The individual steps below explain the underlying pieces. The guided installers keep new worker and collector code under /opt/applyweek and preserve the previous service folders.

One version identifies one compressed file. Git supplies the source commit. SHA-256 identifies the exact bytes that QA tested. The QA watcher installs a candidate automatically. A reviewer decides whether to approve it. Production only switches when an operator runs the promotion command.

This process covers the PHP frontend, its RabbitMQ client and static assets. Install and test compatible backend handlers and database migrations in each environment **before** switching that frontend. Rolling back the website leaves database rows and services alone.

## Offline check

From the repository root run `python3 -B tests/release_test.py` with Python 3.9+, Git and PHP CLI installed. This uses temporary folders and fake configuration, intercepts the preview server and exercises the QA watcher script directly. It does not contact any live service. The test of the non-root wrapper runs under a regular user account.

## One-time setup on Server 1

Run the release tool as `aiden_shal`. It refuses to run as root. Keep the existing QA watcher and web service. Confirm there is no pending request or install before replacing the scripts. From the reviewed checkout run the following once.

```bash
install -m 700 deploy/release.py ~/applyweek-deploy/release.py
install -m 700 --backup=numbered deploy/qa/install.sh ~/applyweek-deploy/qa/install.sh
systemctl is-active applyweek-qa-install.path applyweek-qa-web.service
```

The existing path unit watches `~/applyweek-deploy/qa/request`. The service runs the wrapper and restarts the QA web service after a successful switch. Existing releases, history and `last-good` remain in place.

Before the **first** Production promotion, the administrator should verify the original site still uses `/srv/applyweek/prod/releases/1.0.10/sample`. Keep that release untouched. On a fresh setup only, provision a separate directory for publishing.

```bash
sudo install -d -o aiden_shal -g www-data -m 2750 /srv/applyweek/prod/published
ln -sT /srv/applyweek/prod/releases/1.0.10 /srv/applyweek/prod/published/current
```

The setgid directory lets new releases inherit the web server group. Point the administrator-managed Apache document root and matching directory rules at `/srv/applyweek/prod/published/current/sample`. Allow traversal of the release symlink. Keep directory listings and overrides disabled. Check Apache configuration before reloading and verify the original version is still served. A virtual host pinned to the numbered path will ignore future switches.

Keep `host.ini` and `testRabbitMQ.ini` outside the web root. Only QA also links `local.ini`. Their parent folders are `~/applyweek-dev-frontend`, `~/applyweek-qa-frontend` and `/var/www` respectively for Dev, QA and Production. Verify the relevant service user can read them. No credentials belong in Git, the archive, or test notes.

## How the underlying commands work

Release 1.0.12 has already been approved and promoted. The following examples illustrate individual operations on a hypothetical unused 1.0.13. Use the [guided release sequence](operations.md) for real deployments so the worker, database, logging, collector and account tests run in the required order. Running the individual commands here can skip those checks.

```bash
python3 deploy/release.py build 1.0.13 HEAD
cd ~/applyweek-deploy
python3 release.py preview 1.0.13
```

The builder only exports files on the frontend list, checks syntax, adds `SOURCE_COMMIT` and `sample/version.txt`, then publishes a tarball and a checksum file under `~/applyweek-packages`. Uncommitted edits, sample Apache configuration and placeholder HTML are excluded. When adding a public page, update the file list and its tests for the new version.

Preview uses the same archive with Dev configuration on loopback port 8086. Use a separate browser profile for each environment because cookies can be shared across ports. Stop preview with Ctrl+C. Queue the approved-for-testing candidate.

```bash
python3 release.py request 1.0.13
journalctl -u applyweek-qa-install.service -n 15 --no-pager
curl -fsS http://127.0.0.1:8083/version.txt
cat qa/current/SOURCE_COMMIT qa/last-installed
```

Wait for the service to finish. Verify the version, commit and digest against the build output. On QA, check sign-in, registration, duplicate rejection and the QA error log. Check populated search results, dashboard recommendations, preferences, saving and applying to a listing, history, another user's isolation, logout and protected redirects. Repeat on a small screen. Record what actually passed in `qa/test-results.txt`. An empty state alone cannot verify populated search.

## Approve or reject

Run **one** of these after testing. Approval checks the running directory against the archive and records the exact version and digest as `last-good`. Rejection records a failure and queues the previous known-good release through the same watcher.

```bash
python3 release.py approve 1.0.13
```

For an unapproved candidate that fails, replace the reason with the observed issue.

```bash
python3 release.py reject 1.0.13 "Browse Jobs failed the QA smoke test"
```

Check the QA journal, version and login again. A corrupt archive fails before the switch. Inspect `qa/failed` and `qa/release-history.log`. Fix the issue in Git and use a fresh version. Never overwrite a published archive.

## Promote or roll back

After approval, run `python3 release.py promote 1.0.13`. The installed QA version, approved digest, QA files and archive must agree. The tool links Production settings, preserves the previous target and switches `published/current` atomically. No rebuild takes place.

Verify `version.txt` through the real Production URL, sign in with a designated test account and check the dashboard, listings and logout. Check that logs reach Production only. If PHP workers still serve an old path, ask the administrator to reload the relevant workers and verify again. A symlink change alone cannot prove the HTTP test passed.

For a failed rollout, run `python3 release.py rollback 1.0.13 "Dashboard unavailable"`, replacing the version with the failed **current** version and the reason with the real symptom. Verify the previous version and repeat the smoke test. A rollback from the original 1.0.12 promotion would restore the legacy 1.0.10 site. Future rollbacks compare the previous release to its original package. Review `/srv/applyweek/prod/published/release-history.log` for the result.
