# ApplyWeek operator guide

**December 16, 2026.** Release 1.0.12 is installed in Dev, QA and Production. The private [Production site](https://100.86.240.7/login.php) has two local Apache origins. Use the verification command below to show this deployment. The installation steps later in this guide describe how it was built. The [course checklist](course-checklist.md) separates live evidence from the failure rehearsals.

Run each command separately in **Mac Terminal** from the local checkout. The Mac coordinates the four hosts. The server terminals remain available for diagnosis. SSH and sudo ask for passwords in your terminal. Keep those prompts, real account details and INI files out of recordings.

```bash
cd ~/git_codex/ApplyWeek
git log --oneline --reverse b45e88d..review/applyweek
bash deploy/operate.sh verify 1.0.12
open ../ApplyWeek-Release.html
```

This reads services and release records, checks each public site and refreshes the private dashboard. The browser visit still needs a personal account. The command never submits credentials to the website or triggers an import. Compare host clocks before comparing log times. A clock warning is independent of the deployment result.

## Production replication between Servers 2 and 3

Use `bash deploy/operate.sh replica-check` on the Mac for the cross-server checkpoint. The [receiver guide](production-replica.md) covers manual unlock after a Server 3 reboot, TLS, monitoring, maintenance and recovery. Keep Server 3 read-only.

## Review and source control

Review the replication work on `feature/production-replica-s3` in the Mac checkout or Server 4's `~/git/applyweek-integration`. The deployed website still uses the pinned `review/applyweek` release checkouts. The Mac verification command supplies the updated database checks to Servers 2 and 3 without editing their Git trees. Before another Production deployment, synchronize the reviewed rollout trees and the Mac release reference with the socket-aware installer. Older pinned releases must never run database maintenance against the retired copy. The Mac checkout is `~/git_codex/ApplyWeek`. Servers 1, 2 and 3 have `~/git/applyweek-rollout`. Server 4 has `~/git/applyweek-collector-fix`. Inside any of them, use `git show --stat 372bee9` or omit --stat to see the code. The first 19 commits end at 61a45f2. To read just the newer changes run `git log --reverse --oneline 61a45f2..HEAD`.

The operator checks that the server checkout is clean and matches the Mac branch before each command. Existing integration folders and the user’s old working directories stay separate. Server 4 now runs each installed collector from its own directory under /opt/applyweek. The original configuration remains outside version control.

Keep the current review private. The history includes classroom network addresses, account paths and deployment details. Review the entire branch history before publishing anything. Use a private review remote if those details should stay private. If you later decide to publish to the configured origin, use the Mac checkout.

```bash
git fetch origin
git diff --stat origin/master...review/applyweek
git push -u origin review/applyweek
```

Open a pull request with base master and compare review/applyweek. Inspect Files changed and the checks. A merge commit preserves each commit for review. Pull the merge with `git switch master` then `git pull --ff-only origin master`. Merging source does not activate a website. To keep it local, skip that entire publication sequence. The Git bundle already preserves the branch.

## Preview with current jobs

Open a private browser profile. When a preview is already running, visit http://127.0.0.1:8091/register.php. Otherwise run this from the Mac and wait for READY.

```bash
bash deploy/demo.sh
```

Use invented credentials for the demo. Server 1 fetches city listings twice, checks that the second import preserves job IDs and first arrival dates, and tests two private accounts. This stack uses temporary MySQL, RabbitMQ and PHP processes on loopback. It uses a separate cookie and forwards the preview to the Mac over SSH. Closing the session, Control-C or the one-hour limit ends the demo. Nothing entered here goes into Dev, QA or Production. A live service rollout is a separate task.

## How 1.0.12 was deployed

The operator used `bash deploy/operate.sh finish` on the Mac. For a future release, pass its new version as the second argument. Choose this path only when authorized to promote after automated QA. No need to run individual stages at the same time. SSH and sudo handle their own password prompts directly in Terminal. Use the existing account for the server shown. If there is an error, keep the last non-sensitive lines and stop to diagnose. Restarting this command checks the installed Dev worker, site configuration, timers, test evidence, and served version. A partially completed worker migration or import may repeat. No passwords are stored by the command.

It compares the SHA-256 with the original archive, sets up Dev and TLS if needed and starts the log services. The new service account hashes have already been transferred over SSH. The command checks Dev and QA using two labeled accounts per environment. It requires the same logs on four hosts with separate duplicate-registration event IDs in Dev and QA. It records conditional authorization separately from manual QA approval. On Server 1 the public certificate is copied to the parent folder as ApplyWeek-site.crt for the Mac checks. The command stops if that copy changes and leaves the Mac trust store alone.

Promotion stages the QA-approved files without changing the public link, migrates the Production worker, then requests a real import with a positive saved count. It asks the worker to confirm planner tables and jobs using the new release under the Apache account. Only then does it switch the website. The final checks confirm the version, rendered form fields, redirects and certificate. Check a signed-in Production account before the optional local pair. Website rollback does not reverse database changes.

## Live release order

The first candidate is **1.0.12**, from 372bee9. It is already built and staged. A staged release is a prepared folder. The running service can still be using a different one. The dashboard in ~/git_codex/ApplyWeek-Release.html shows what is actually being served. Refresh with `bash deploy/refresh.sh`. Only the private report on Server 1 refreshes automatically while its user manager is running.

1. **Prepare Dev and HTTPS.** Run `bash deploy/operate.sh prepare` once during a quiet period. Server 2 checks Dev, saves a private backup, restores it in isolation, compares the data and tries the migration twice. It then updates the Dev database and worker. Server 1 sets up the Apache release link and installs a 90-day, self-signed classroom certificate on the existing Production site. It checks redirects and TLS before keeping the change. The site version stays the same. If you already did these two steps from individual terminals, skip this command. See [database](db-install.md) and [HTTPS](https.md). If one fails, correct and repeat only the failed step.
2. **Provision the broker.** The operator approved sending the six service password hashes to Server 3 over SSH. New systems need their own private staging. The account helper creates new local service secrets. The broker needs a private JSON input per role in ~/.config/applyweek/incoming, containing just the named RabbitMQ verifiers. Never put those files in Git. The source role can publish sanitized snapshots. The web, worker and collector roles can each read only their own copy queues. The Dev and QA collectors have separate credentials. The existing Production account remains on Server 4.
3. **Enable [distributed logging](events.md).** Once the broker inputs have been staged, run `bash deploy/operate.sh logs`. It updates the three log writers, enables the publisher and then the three mirror timers on each receiving server. Compare SHA-256 values after two minutes. Earlier log entries may have no ID.
4. **Test Dev.** Run `bash deploy/operate.sh dev`. Server 4 imports the real data. Server 1 checks the worker, switches Dev and exercises two labeled accounts. These accounts remain in the Dev database. Open Dev through your existing port 8085 tunnel. Try a search, agency and level filters, saved jobs, history, and logout.
5. **Test QA.** Run `bash deploy/operate.sh qa`. It requires the same package that passed Dev. It migrates QA, switches its worker, imports data and uses the systemd watcher to install the candidate. A failed account check queues the last good QA package. An installer failure leaves the old site up. Confirm the two-account workflow and manual checks on port 8083. Check the new duplicate registration ID on all four hosts.
6. **Record human acceptance.** Only after reviewing the QA site and evidence, run `bash deploy/operate.sh approve`. Confirm the QA digest in the report. Approval is a decision separate from uploading code.
7. **Promote after sign-off.** Schedule the Production change. Verify the database backup plan, the previous site, the HTTPS URL and the live QA approval. Then run `bash deploy/operate.sh production`. It migrates Production, switches the worker and existing collector service, and promotes the byte-identical archive. Production HTTP checks use the public certificate without creating accounts. A failed web check requests rollback. Test login, populated jobs, saving a job and logout using a designated account. Database rows are preserved on website rollback.
8. **Optional second web process.** After a successful direct HTTPS login, run `bash deploy/operate.sh standby` once. [Two private Apache origins](web-pair.md) can cover an individual process failure. They share the same host, gateway and storage. The database has a separate read-only receiver. The broker and application still need coordinated recovery for a host outage.

For a new version after 1.0.12 build it once on Server 1 with `bash deploy/hosts/web.sh build 1.0.13`. Pass the same version as the second argument to each Mac release command. Never overwrite a published archive.

## Stopping a rollout

If a command fails, stop at that environment. There is no single transaction across machines. The previous website can continue to use the updated worker. A worker change or additive migration can remain in place even if the website is rolled back.

- Check `journalctl -u applyweek-qa-install.service -n 15 --no-pager` on Server 1. For a future unapproved QA candidate such as 1.0.13 use `python3 -B deploy/release.py reject 1.0.13 "describe the issue"` inside its checkout. Check the version served after the watcher finishes.
- To revert a promoted 1.0.12 on Server 1 use `bash deploy/hosts/web.sh rollback 1.0.12 "describe the issue"`. Verify a real login afterward. Revert the worker only after removing dependent pages and pausing that environment’s imports. Server 2's worker installer accepts the selected environment followed by --restore-original to return to the original unit.
- Check timer status on Server 4 with `systemctl list-timers --all 'applyweek*'`. Pause one extra importer with `sudo systemctl disable --now applyweek-collector@qa.timer`, substituting dev as appropriate. Keep the Production timer unchanged unless its own release is under maintenance.
- Preserve live data. Review unsupported password formats with the account owner. An aggregate audit cannot identify a safe replacement password. Use an authorized reset and revoke existing sessions. Never try to turn an unknown stored value into a new password by hashing it again.

## Evidence to record

Show the release dashboard before and after approval. Show the same SHA-256, QA rejection and recovery on disposable releases, HTTPS, account tests, scheduled collection and a single error ID on four hosts. Run `sudo ufw status verbose` locally on each host to review permitted routes and verify the correct interface for HTTPS. Never change firewall rules during a remote demonstration. For [the standby rehearsal](standby.md) show the isolated tests and clearly identify the limits. Record the live deployment evidence first if the instructor assigns additional requirements after that milestone.
