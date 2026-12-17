"""Back up one ApplyWeek database, restore it offline, then add the planner."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import os
from pathlib import Path
import pwd
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
SCHEMAS = {"dev": "applyweek_dev", "qa": "applyweek_qa", "prod": "login"}
LIVE = Path("/run/mysqld/mysqld.sock")
PRODUCTION = Path("/run/applyweek-hsb/mysql.sock")
ADMIN = Path("/etc/applyweek-hsb/client.cnf")
READY = Path("/var/lib/applyweek-primary-ready")
BACKUPS = Path("/var/backups/applyweek")
ENV = {"PATH": "/usr/sbin:/usr/bin:/bin", "LANG": "C.UTF-8",
       "MYSQL_TEST_LOGIN_FILE": "/nonexistent", "MYSQL_HISTFILE": "/dev/null"}


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def run(args, step, data=None, **options):
    # Never echo raw database errors, SQL, account names or row data.
    result = subprocess.run(args, input=data, cwd="/", env=ENV,
                            stderr=subprocess.PIPE, timeout=120, **options)
    error = re.search(rb"ERROR [0-9]+", result.stderr)
    check(result.returncode == 0, step + " failed" + (" " + error[0].decode() if error else ""))
    return result.stdout


def client(program, sock):
    # Never use the Production administrator credential for a rehearsal or shared instance.
    options = "--defaults-file=" + str(ADMIN) if sock == PRODUCTION else "--no-defaults"
    return [program, options, "--protocol=socket", "--socket=" + str(sock),
            "--user=root", "--default-character-set=utf8mb4"]


def sql(sock, query, db=None):
    cmd = client("mysql", sock) + ["--connect-timeout=4", "--batch", "--skip-column-names", "--binary-mode"]
    if db:
        cmd.append(db)
    if isinstance(query, str):
        query = query.encode()
    return run(cmd, "Database query", query, stdout=subprocess.PIPE).decode().strip()


def dump(sock, db, path):
    # The same stable export options let us compare restored rows byte for byte.
    cmd = client("mysqldump", sock) + [
        "--single-transaction", "--quick", "--routines", "--events", "--triggers",
        "--set-gtid-purged=OFF", "--no-tablespaces", "--hex-blob", "--order-by-primary",
        "--skip-extended-insert", "--skip-comments", "--skip-dump-date", db]
    with path.open("xb") as output:
        run(cmd, "Backup", stdout=output)
        output.flush()
        os.fsync(output.fileno())
    check(path.stat().st_size > 0, "Empty backup")


def digest(path, rows_only=False):
    value = hashlib.sha256()
    with path.open("rb") as data:
        for line in data:
            if not rows_only or line.startswith(b"INSERT INTO "):
                value.update(line)
    return value.hexdigest()


@contextmanager
def scratch():
    # TCP, the X plugin, background events and binary logging stay disabled.
    # When called by sudo, only the database daemon runs as the mysql user.
    with tempfile.TemporaryDirectory(prefix="aw-restore-", dir="/tmp") as dirname:
        home = Path(dirname)
        account = {}
        if os.geteuid() == 0:
            user = pwd.getpwnam("mysql")
            os.chown(home, user.pw_uid, user.pw_gid)
            account = dict(user=user.pw_uid, group=user.pw_gid, extra_groups=[])
        sock = home / "test.sock"
        command = ["/usr/sbin/mysqld", "--no-defaults", "--datadir=" + str(home / "data"),
                   "--tmpdir=" + dirname, "--socket=" + str(sock), "--pid-file=" + dirname + "/my.pid",
                   "--skip-networking", "--mysqlx=OFF", "--event-scheduler=OFF", "--skip-log-bin",
                   "--secure-file-priv=NULL", "--performance-schema=OFF", "--innodb-buffer-pool-size=32M",
                   "--innodb-redo-log-capacity=16M", "--innodb-log-buffer-size=4M"]
        run(command + ["--initialize-insecure"], "Scratch initialization", stdout=subprocess.DEVNULL,
            **account)
        proc = subprocess.Popen(command, env=ENV, cwd="/", stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, **account)
        try:
            for _ in range(200):
                check(proc.poll() is None, "Scratch database exited early")
                if sock.is_socket():
                    try:
                        status = sql(sock, "SELECT @@datadir,@@skip_networking")
                    except RuntimeError:
                        continue
                    check(status == dirname + "/data/\t1", "Unexpected scratch instance")
                    yield sock
                    return
                time.sleep(.15)
            raise RuntimeError("Scratch database did not start")
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


def check_base(sock, db):
    check(sql(sock, "SELECT DATABASE(), @@read_only, @@super_read_only", db) == db + "\t0\t0",
          "Unexpected schema or a read-only database")
    check(sql(sock, """SELECT COUNT(*) FROM information_schema.tables
        WHERE table_schema=DATABASE() AND engine='InnoDB'
        AND table_name IN ('users','sessions','applyweek_jobs')""", db) == "3",
          "Missing InnoDB account, session or job table")
    check(sql(sock, """SELECT COUNT(*) FROM information_schema.columns
        WHERE table_schema=DATABASE() AND
        ((table_name='users' AND column_name='id' AND column_type='int unsigned')
        OR (table_name='applyweek_jobs' AND column_name='job_id'
        AND column_type='varchar(32)' AND collation_name='utf8mb4_unicode_ci'))""", db) == "2",
          "Incompatible account or job key")
    return sql(sock, "SHOW TABLES", db)


def migrate(sock, db, change):
    # Bound both metadata and row lock waits if the site is busy.
    sql(sock, b"SET lock_wait_timeout=8, innodb_lock_wait_timeout=8;\n" + change, db)
    check(sql(sock, """SELECT COUNT(*) FROM applyweek_jobs
        WHERE first_collected_at IS NULL""", db) == "0", "Incomplete job backfill")
    sql(sock, """SELECT user_id, career_level, keywords FROM applyweek_preferences LIMIT 0;
        SELECT user_id, job_id, status, week_start, updated_at FROM applyweek_actions LIMIT 0""", db)
    keys = sql(sock, """SELECT table_name,GROUP_CONCAT(column_name ORDER BY ordinal_position)
        FROM information_schema.key_column_usage WHERE table_schema=DATABASE()
        AND table_name IN ('applyweek_actions','applyweek_preferences') AND constraint_name='PRIMARY'
        GROUP BY table_name ORDER BY table_name""", db)
    check(keys == "applyweek_actions\tuser_id,job_id\napplyweek_preferences\tuser_id",
          "Unexpected planner keys")


def rehearse(db, backup, tables, change):
    # Only a socket created here can ever receive a restore.
    with scratch() as sock:
        sql(sock, f"CREATE DATABASE `{db}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
        with backup.open("rb") as source:
            run(client("mysql", sock) + ["--binary-mode", db], "Restore", stdin=source,
                stdout=subprocess.DEVNULL)
        check(check_base(sock, db) == tables, "Restored table list differs")
        with tempfile.TemporaryDirectory(dir=backup.parent) as tmp:
            copy = Path(tmp) / "restored.sql"
            dump(sock, db, copy)
            check(digest(backup, True) == digest(copy, True), "Restored rows differ")
        migrate(sock, db, change)
        migrate(sock, db, change)


def access(target, propose=False):
    # The PHP helper reads the existing worker's private INI under its own identity.
    worker = pwd.getpwnam("aiden_shal")
    cmd = ["runuser", "-u", worker.pw_name, "--", "env", "HOME=" + worker.pw_dir,
           "/usr/bin/php", "--", target]
    if propose:
        cmd.append("--print-grants")
    return run(cmd, "Worker access check", (ROOT / "tools/planner_access.php").read_bytes(),
               stdout=subprocess.PIPE).decode()


def checked_grants(db, proposed):
    # Accept exactly two table grants for one local application user.
    found = re.search(r" TO '([A-Za-z0-9_-]+)'@'(localhost|127\.0\.0\.1)';", proposed)
    check(found and found[1].lower() != "root", "Unexpected application account")
    account = f"'{found[1]}'@'{found[2]}'"
    expected = (f"GRANT SELECT, INSERT, UPDATE ON `{db}`.`applyweek_preferences` TO {account};\n"
                f"GRANT SELECT, INSERT, UPDATE, DELETE ON `{db}`.`applyweek_actions` TO {account};\n")
    check(proposed == expected, "Unexpected application grant, stopped before migration")
    return expected


def target_socket(target):
    if target in ("dev", "qa"):
        return LIVE
    check(target == "prod", "Unknown deployment environment")
    check(READY.is_file() and not READY.is_symlink() and READY.stat().st_uid == 0
          and not READY.stat().st_mode & 0o022, "Dedicated Production cutover is not complete")
    check(ADMIN.is_file() and not ADMIN.is_symlink() and ADMIN.stat().st_uid == 0
          and not ADMIN.stat().st_mode & 0o077, "Check private Production client settings")
    return PRODUCTION


def deployment_tables(target, sock):
    check(sock == target_socket(target) and sock.is_socket(), "Check the selected database socket")
    db = SCHEMAS[target]
    expected = "49002" if target == "prod" else "1"
    check(sql(sock, "SELECT @@server_id", db) == expected, "Wrong database instance")
    return check_base(sock, db)


def install(target, check_only):
    db = SCHEMAS[target]
    check(os.geteuid() == 0 and socket.gethostname().split(".")[0] == "it490server2",
          "Run with sudo on it490server2")
    sock = target_socket(target)
    change = (ROOT / "sql/002_planner.sql").read_bytes()
    grants = checked_grants(db, access(target, True))
    tables = deployment_tables(target, sock)
    estimate = int(sql(sock, """SELECT SUM(data_length+index_length) FROM information_schema.tables
        WHERE table_schema=DATABASE()""", db))
    for path in ("/tmp", "/var/backups"):
        check(shutil.disk_usage(path).free > 4 * estimate + 256 * 1024**2,
              "Insufficient restore space on " + path)
    print(f"PASS {target} schema, account and free space")
    if check_only:
        return

    BACKUPS.mkdir(mode=0o700, exist_ok=True)
    check(not BACKUPS.is_symlink() and BACKUPS.stat().st_uid == 0 and BACKUPS.stat().st_mode & 0o077 == 0,
          "Expected a root-only backup directory")
    with (BACKUPS / "migration.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        folder = Path(tempfile.mkdtemp(prefix=f"{target}-{stamp}-", dir=BACKUPS))
        backup = folder / (db + ".sql")
        dump(sock, db, backup)
        checksum = digest(backup)
        (folder / "SHA256SUMS").write_text(f"{checksum}  {backup.name}\n")
        print("Private snapshot", backup)
        rehearse(db, backup, tables, change)
        check(checksum == digest(backup), "Snapshot changed during restore")
        (folder / "restore-tested").touch()
        print("PASS isolated restore, table and row comparison, two migration runs")
        check(deployment_tables(target, sock) == tables and grants == access(target, True),
              "Database or account changed during rehearsal")
        print("Applying planner migration to", db)
        migrate(sock, db, change)
        # Only Server 2 has the worker account. Keep its GRANT out of the data stream.
        local = "SET SESSION sql_log_bin=0;\n" if target == "prod" else ""
        sql(sock, local + grants, db)
        access(target)
        print(f"PASS {target} planner schema and worker privileges")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", choices=SCHEMAS)
    parser.add_argument("--check", action="store_true", help="Read-only prerequisites")
    args = parser.parse_args()
    os.umask(0o077)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    try:
        install(args.target, args.check)
    except (RuntimeError, OSError, KeyError, subprocess.TimeoutExpired) as error:
        print("Database step stopped.", error, file=sys.stderr)
        sys.exit(1)
