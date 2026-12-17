"""Check grant boundaries. --lab also restores made-up rows on private MySQL sockets."""
import importlib.util
import os
from pathlib import Path
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("installer", ROOT / "deploy/db/install.py")
db = importlib.util.module_from_spec(spec)
spec.loader.exec_module(db)


def expect_failure(function, *args):
    try:
        function(*args)
    except RuntimeError:
        return
    raise AssertionError("Unsafe request was accepted")


def test_grants():
    dev = ("GRANT SELECT, INSERT, UPDATE ON `applyweek_dev`.`applyweek_preferences` TO 'demo'@'localhost';\n"
           "GRANT SELECT, INSERT, UPDATE, DELETE ON `applyweek_dev`.`applyweek_actions` TO 'demo'@'localhost';\n")
    assert db.checked_grants("applyweek_dev", dev) == dev
    for rejected in (dev.replace("dev", "qa"), dev.replace("demo", "root"),
                     dev.replace("localhost", "%"), dev + "DROP DATABASE login;",
                     dev.replace("demo", "other", 1), dev.replace("UPDATE", "ALL")):
        expect_failure(db.checked_grants, "applyweek_dev", rejected)
    print("PASS target, privilege and local-account restrictions")


def test_routes():
    for env in ('dev', 'qa'):
        assert db.target_socket(env) == db.LIVE
    for sock in (db.LIVE, Path('/tmp/aw-restore-lab/test.sock')):
        assert db.client('mysql', sock)[1] == '--no-defaults'
    for command in ('mysql', 'mysqldump'):
        args = db.client(command, db.PRODUCTION)
        assert args[1] == '--defaults-file=/etc/applyweek-hsb/client.cnf'
        assert '--socket=/run/applyweek-hsb/mysql.sock' in args
    marker = MagicMock()
    admin = MagicMock()
    for path in (marker, admin):
        path.is_file.return_value = True
        path.is_symlink.return_value = False
        path.stat.return_value.st_uid = 0
        path.stat.return_value.st_mode = 0o600
    with patch.object(db, 'READY', marker), patch.object(db, 'ADMIN', admin):
        assert db.target_socket('prod') == db.PRODUCTION
        expect_failure(db.deployment_tables, 'prod', db.LIVE)
        for path in (marker, admin):
            path.is_file.return_value = False
            expect_failure(db.target_socket, 'prod')
            path.is_file.return_value = True
            path.stat.return_value.st_mode = 0o666
            expect_failure(db.target_socket, 'prod')
            path.stat.return_value.st_mode = 0o600
        with patch.object(Path, 'is_socket', return_value=True), patch.object(db, 'sql', return_value='1'):
            expect_failure(db.deployment_tables, 'prod', db.PRODUCTION)
    print("PASS dedicated database, marker, socket and administrator credential checks")


def test_worker(home, source, name):
    # Use the same stdin and CLI arguments as the installer. Point the fixture
    # at the private socket only. A missing socket must never fall back to TCP.
    code = (ROOT / "tools/planner_access.php").read_bytes()
    assert code.count(b"new mysqli('127.0.0.1',") == 1
    code = code.replace(b"new mysqli('127.0.0.1',", b"new mysqli('localhost',")
    worker = home / "applyweek-dev-backend/config/private"
    worker.mkdir(parents=True)
    password = secrets.token_hex(16)
    (worker / "database.ini").write_text(f"user=demo\npassword={password}\ndatabase={name}\n")
    db.sql(source, f"CREATE USER 'demo'@'localhost' IDENTIFIED BY '{password}'")
    db.sql(source, f"GRANT SELECT ON {name}.users TO 'demo'@'localhost'")

    def check_worker(*extra):
        return subprocess.run(["php", "-d", "mysqli.default_socket=" + str(source), "--", "dev", *extra],
                              input=code, env=dict(db.ENV, HOME=str(home)), capture_output=True)

    result = check_worker("--print-grants")
    assert result.returncode == 0
    grants = db.checked_grants(name, result.stdout.decode())
    db.sql(source, grants.replace(", DELETE", ""), name)
    assert check_worker().returncode == 1
    db.sql(source, grants, name)
    assert check_worker().returncode == 0
    print("PASS PHP helper detects missing DELETE, then verifies grants")


def lab():
    db.check(os.geteuid() != 0, "Run the lab as an ordinary account")
    os.umask(0o077)
    with TemporaryDirectory() as tmp, db.scratch() as source:
        name = "applyweek_dev"
        db.sql(source, f"CREATE DATABASE {name} CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
        for script in ("000_accounts.sql", "001_applyweek_jobs.sql"):
            db.sql(source, (ROOT / "sql" / script).read_bytes(), name)
        db.sql(source, """INSERT INTO users (name,screenname,email,password)
            VALUES ('Test','demo','test@example.invalid','fixture');
            INSERT INTO applyweek_jobs VALUES ('1',JSON_OBJECT('agency','Parks 🗽'),'2020-08-15 10:20:30')""", name)
        tables = db.check_base(source, name)
        change = (ROOT / "sql/002_planner.sql").read_bytes()
        backup = Path(tmp) / "test.sql"
        db.dump(source, name, backup)
        assert backup.stat().st_mode & 0o777 == 0o600
        db.rehearse(name, backup, tables, change)
        assert db.check_base(source, name) == tables, "Rehearsal modified the source"
        broken = Path(tmp) / "broken.sql"
        broken.write_bytes(backup.read_bytes()[:120])
        expect_failure(db.rehearse, name, broken, tables, change)
        db.migrate(source, name, change)
        db.sql(source, "UPDATE applyweek_jobs SET collected_at='2022-01-01'", name)
        db.migrate(source, name, change)
        assert db.sql(source, "SELECT first_collected_at FROM applyweek_jobs", name) == "2020-08-15 10:20:30"
        print("PASS backup, isolated restore, truncation detection, safe repeat backfill")
        test_worker(Path(tmp), source, name)


if __name__ == "__main__":
    test_grants()
    test_routes()
    if sys.argv[1:] == ["--lab"]:
        lab()
