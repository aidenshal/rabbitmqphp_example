# Upgrade one ApplyWeek database

Use the reviewed checkout on **it490server2**. The existing PHP worker uses its own local MySQL account. The administrator takes a backup and adds the planner tables. The website never gets the administrator's password.

## Before deploying the new worker

Use the same target for every step of a release. Start with Dev. Run QA after Dev passes. Schedule Production after QA approval. The three targets are `dev` (applyweek_dev), `qa` (applyweek_qa) and `prod` (login).

From the checkout root run the read-only check on Server 2.

```bash
sudo bash deploy/db/install.sh dev --check
```

This checks the local worker account, database, table engines, keys and disk space. It uses the original worker configuration paths in [the access checker](../tools/planner_access.php). Keep the environment's INI files private. The installer expects MySQL 8.4, PHP with mysqli, Python 3 and the existing `mysql` and `aiden_shal` OS accounts.

Dev and QA use the administrator socket at `/run/mysqld/mysqld.sock` on MySQL server ID 1. Production uses `/run/applyweek-hsb/mysql.sock` on server ID 49002. Even `prod --check` requires the root-owned cutover marker `/var/lib/applyweek-primary-ready` and private administrator settings at `/etc/applyweek-hsb/client.cnf`. If either is missing, stop and check the migration. The installer never changes the old `login` copy. The Production worker's permissions stay local to Server 2 because only the application data and schema belong in the replication stream.

During a quiet period between imports, run the installation.

```bash
sudo bash deploy/db/install.sh dev
```

1. The installer exports one database to a unique root-only directory under `/var/backups/applyweek`. It writes a SHA-256 checksum. Keep that folder private since it contains real account data.
2. A temporary MySQL process runs with its own files and a Unix socket inside a private directory. It has no TCP listener. The installer restores the export there, compares table names and exported rows, then tries the migration twice. The temporary instance goes away afterwards. A successful rehearsal adds a `restore-tested` file beside the backup.
3. The installer checks the target again and applies [002_planner.sql](../sql/002_planner.sql). It adds the first collection date, saved preferences and per-user decisions. Existing jobs start with the only known timestamp. A repeat run keeps dates already filled in.
4. The installer grants the existing local account read, insert and update access on the two planner tables plus delete access on job decisions for the undo button. It verifies the account can use them. Existing broader grants remain unchanged.

Wait for the final `PASS ... planner schema and worker privileges` before switching the worker. Run `php tools/planner_access.php dev` as the normal account to repeat the access check. An installation only changes the database. The worker, site and collector have separate releases.

## Failure and recovery

Keep the previous worker running if a step fails. A failure before “Applying planner migration” leaves the selected schema untouched. MySQL may commit individual table changes after that point. Fix the cause and repeat the same target. Older workers ignore the new tables. Run the backfill again if an older collector imported jobs during rollback. Never send the dump to a browser, commit it, or restore it over a live site. For recovery, have the DBA verify the private checksum, restore to a new isolated instance and review any writes since the backup before switching traffic. This is a logical schema backup. System accounts and server settings need separate administration.

## Show it safely

From a regular account, run `python3 -IB tests/db_install.py --lab` on Server 2. It uses invented records in disposable MySQL instances. It checks a successful restore, refuses a truncated dump and confirms the original date survives a second migration. Use `python3 -IB tests/db_install.py` on a Mac for offline checks of grant rules and database selection.
