# Rolling out the weekly planner

Use [the operator guide](operations.md) for the installed four-host setup. The individual steps below explain the underlying pieces. The guided installers keep new worker and collector code under /opt/applyweek and preserve the previous service folders.

The new pages expect a newer get_jobs response. Roll out dependencies first in each environment. Use credentials already installed on that machine. Keep environment settings, database backups and event logs out of version control.

| Target | MySQL database | RabbitMQ vhost | Server 2 worker folder in the service user's home | Website |
|---|---|---|---|---|
| Dev | applyweek_dev | applyweek_dev | applyweek-dev-backend | Server 1 port 8085 |
| QA | applyweek_qa | applyweek_qa | applyweek-qa-backend | Server 1 port 8083 |
| Production | login | testhost | git/applyweek-integration | Apache |

## Database first

For existing installations, take a private backup and confirm it can be restored. Check that users.id is INT UNSIGNED and applyweek_jobs.job_id is VARCHAR(32) with utf8mb4_unicode_ci collation. These matched on all three inspected schemas. For a fresh database create it with utf8mb4_unicode_ci, then load sql/000_accounts.sql and sql/001_applyweek_jobs.sql first. Existing accounts and sessions need no rebuild.

Use the reviewed source on Server 2. The example below is for Dev only. Run migrations as the database administrator during a planned release window. Schema changes may commit independently, so verify the resulting tables even after a failure.

```bash
sudo mysql applyweek_dev < sql/002_planner.sql
php tools/planner_access.php dev
```

If access is missing, use the following to **print** the proposed SQL in a private terminal. It identifies the existing local application account. Review the database, account and rights before applying either statement through the database administrator. Never post the account output in a recording.

```bash
php tools/planner_access.php dev --print-grants
```

Preferences use SELECT, INSERT and UPDATE. Actions also need DELETE to clear a decision. Existing Production schema-wide rights may already cover both new tables. Repeat the check until both show ready. Repeat the migration and check for QA with applyweek_qa and qa, then for Production with login and prod after approval.

## Worker, collection and pages

1. Back up each current worker outside its deployment directory. Stage the reviewed testRabbitMQServer.php, login.php.inc, planner.php.inc, logging/events.php, rabbitMQLib.inc, get_host_info.inc and path.inc together. Keep the logging subdirectory. Preserve host.ini, testRabbitMQ.ini and config/private/database.ini from that environment. The new worker determines the log destination by vhost, so leave out the legacy replacement patches under deploy/qa-backend.
2. Check the three log writers before changing worker traffic. Server 3 has untracked Dev writer files. Save and compare them before installing the reviewed files. See [event copies](events.md).
3. Restart just the intended worker after its files and schema are ready. Check its journal, then confirm one request consumer and one log consumer on the intended vhost. Verify the previous UI still works. When deploying Production use the reviewed, merged release. Do not use Server 4's collector worktree as a live service path.
4. Stage [the collector](collectors.md) on Server 4, retaining the target-specific private INI files. Start with Dev. Check that repeated imports do not duplicate job IDs. Confirm actual Student and Entry-Level data before recording populated filters.
5. Follow [the release steps](releases.md) to build from a commit, preview, install on QA, test, approve and promote the same archive. Use the [TLS setup](https.md) with the stable release link. Repeat all browser checks with separate profiles for Dev, QA and Production. Cookies on the same hostname may be shared across ports.
6. If the new frontend fails, restore the previous approved website before rolling back a worker. Pause new imports until the worker is healthy. The old worker ignores the new tables. Preserve planner data and rerun the migration backfill before returning to the new version if old imports occurred.

## Account formats

`php tools/password_audit.php /path/to/config/private/database.ini` prints aggregate counts only. An unknown format means it needs private review. It does not prove the value was plaintext. PHP [describes recognized formats here](https://www.php.net/manual/en/function.password-get-info.php). Verify ownership, use an approved password-reset procedure for unsupported accounts, revoke affected sessions and rerun the count. Do not hash a legacy stored value again or assign everyone a shared password. The audit never changes user data.
