#!/usr/bin/env python3
"""D11 practice run. Two disposable MySQL 8.4 databases and one writer at a time.

Run as a regular user on Ubuntu with python3 ha/replica_lab.py --run.
There is deliberately no option to provide existing hosts, files or databases.
"""
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time


SERVER = '/usr/sbin/mysqld'
CLIENT = '/usr/bin/mysql'
ROOT = Path(__file__).resolve().parents[1]
DATABASES = ['login', 'applyweek_dev', 'applyweek_qa']


def check(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def new_password():
    return 'Aa7!' + secrets.token_hex(12)


class Node:
    def __init__(self, root, name, server_id):
        self.name = name
        self.home = root / name
        self.home.mkdir(mode=0o700)
        self.data = self.home / 'data'
        self.socket = self.home / 'db.sock'
        self.client = self.home / 'client.cnf'
        self.log = self.home / 'startup.log'
        self.port = None
        self.process = None
        self.replica_password = new_password()
        self.worker_password = new_password()
        self.env = {
            'PATH': '/usr/sbin:/usr/bin:/bin',
            'HOME': str(self.home),
            'MYSQL_TEST_LOGIN_FILE': str(self.home / 'unused'),
            'MYSQL_HISTFILE': os.devnull,
        }
        self.command = [
            SERVER, '--no-defaults', f'--datadir={self.data}', f'--tmpdir={self.home}',
            f'--socket={self.socket}', f'--pid-file={self.home}/mysqld.pid',
            f'--server-id={server_id}', '--mysqlx=OFF', '--skip-name-resolve',
            '--performance-schema=OFF', '--innodb-buffer-pool-size=32M',
            '--innodb-redo-log-capacity=16M', '--innodb-log-buffer-size=4M',
            '--key-buffer-size=1M', '--max-connections=16', '--table-open-cache=64',
            '--secure-file-priv=NULL', '--require-secure-transport=ON',
        ]

    def sql(self, statement, headers=False):
        # Every administrative connection uses our private socket, never TCP.
        check(self.process is not None and self.process.poll() is None,
              f'{self.name} server is down')
        config = f'--defaults-file={self.client}' if self.client.exists() else '--no-defaults'
        command = [CLIENT, config, '--user=root', '--protocol=SOCKET', f'--socket={self.socket}',
                   '--batch', '--skip-column-names', '--raw', '--connect-timeout=2']
        if headers:
            command.remove("--skip-column-names")
        result = subprocess.run(command, cwd=self.home, env=self.env, input=statement + '\n',
                                text=True, capture_output=True, timeout=25)
        # Some SQL statements contain ephemeral passwords. Never print the query.
        error = re.search(r'ERROR [0-9]+', result.stderr)
        check(result.returncode == 0, f'{self.name} query failed '
              + (error.group() if error else 'without a MySQL error code'))
        return result.stdout.strip()

    def start(self, offline=False):
        check(self.process is None, 'Cannot start a second process on the same directory')
        if offline:
            options = ['--skip-networking', '--skip-log-bin']
        else:
            check(self.client.is_file() and self.port and self.port >= 10240,
                  'Set credentials and reserve a high port first')
            options = [
                '--bind-address=127.0.0.1', f'--port={self.port}', '--super-read-only=ON',
                '--log-bin=lab-bin', '--relay-log=lab-relay', '--binlog-format=ROW',
                '--gtid-mode=ON', '--enforce-gtid-consistency=ON', '--log-replica-updates=ON',
                '--binlog-do-db=login', '--replicate-wild-do-table=login.%',
                '--replica-parallel-workers=1',
            ]
        with self.log.open('ab') as log:
            self.process = subprocess.Popen(self.command + options, cwd=self.home,
                                            env=self.env, stdout=log, stderr=log,
                                            start_new_session=True)
        deadline = time.monotonic() + 40
        while time.monotonic() < deadline and self.process.poll() is None:
            if self.socket.is_socket():
                try:
                    if self.sql('SELECT @@datadir') == str(self.data) + '/':
                        return
                except RuntimeError:
                    pass  # The socket can appear just before the server is ready.
            time.sleep(0.2)
        raise RuntimeError(f'{self.name} did not start in its own directory')

    def stop(self):
        # Use the process object we created, never a name, pid file or systemd.
        if self.process is not None:
            if self.process.poll() is None:
                self.process.terminate()
                try:
                    self.process.wait(timeout=25)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait()
            self.process = None

    def prepare(self):
        self.data.mkdir(mode=0o700)
        with self.log.open('ab') as log:
            subprocess.run(self.command + ['--initialize-insecure', '--skip-networking',
                                           '--skip-log-bin'],
                           cwd=self.home, env=self.env, stdout=log, stderr=log,
                           check=True, timeout=90)
        # Bootstrap only on a socket inside a 0700 directory. Set both passwords
        # before enabling loopback TCP. The two nodes share no application data.
        self.start(offline=True)
        password = new_password()
        self.sql(f"""
            ALTER USER 'root'@'localhost' IDENTIFIED BY '{password}';
            CREATE USER 'lab_replica'@'127.0.0.1' IDENTIFIED BY '{self.replica_password}' REQUIRE SSL;
            GRANT REPLICATION SLAVE ON *.* TO 'lab_replica'@'127.0.0.1';
        """)
        self.client.write_text(f'[client]\nuser=root\npassword={password}\n'
                               f'protocol=SOCKET\nsocket={self.socket}\n')
        schema = '\n'.join((ROOT / 'sql' / file).read_text() for file in
                           ['000_accounts.sql', '001_applyweek_jobs.sql', '002_planner.sql'])
        for db in DATABASES:
            self.sql(f'CREATE DATABASE {db} CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci; '
                     f'USE {db}; CREATE TABLE replica_probe (marker VARCHAR(30) PRIMARY KEY);\n'
                     + schema)
        self.sql(f"""
            CREATE USER 'lab_worker'@'localhost' IDENTIFIED BY '{self.worker_password}';
            GRANT SELECT, INSERT, UPDATE, DELETE ON login.* TO 'lab_worker'@'localhost';
        """)
        self.stop()

    def student(self, step):
        # Pass the temporary password on stdin. No live INI files enter the lab.
        check(not self.fenced() and self.socket.is_socket(), 'Student needs a live writer')
        result = subprocess.run(['php', '../replica_student.php', step], cwd=self.home,
                                env=self.env, input=self.worker_password, text=True,
                                capture_output=True, timeout=25)
        check(result.returncode == 0, f'{self.name} student check failed at {step}')
        print(f'PASS {self.name} student workflow: {step}', flush=True)

    def follow(self, source):
        check(source.sql('SELECT @@port') == str(source.port), 'Unexpected source port')
        self.sql(f"""
            CHANGE REPLICATION SOURCE TO
                SOURCE_HOST='127.0.0.1', SOURCE_PORT={source.port},
                SOURCE_USER='lab_replica', SOURCE_PASSWORD='{source.replica_password}',
                SOURCE_SSL=1, SOURCE_SSL_CA='{source.data}/ca.pem',
                SOURCE_AUTO_POSITION=1, SOURCE_CONNECT_RETRY=1, SOURCE_RETRY_COUNT=20;
            START REPLICA;
        """)

    def wait_for_replica(self):
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            status = self.sql('SHOW REPLICA STATUS\\G', headers=True)
            if 'Replica_IO_Running: Yes' in status and 'Replica_SQL_Running: Yes' in status:
                return
            time.sleep(0.4)
        errors = re.findall(r'Last_(?:IO|SQL)_Errno: [0-9]+', status)
        raise RuntimeError(f'{self.name} replication did not start {errors}')

    def catch_up(self, source):
        gtid = source.sql('SELECT @@GLOBAL.gtid_executed')
        if not gtid:
            return  # Brand-new nodes have no transactions to wait for.
        check(self.sql(f"SELECT WAIT_FOR_EXECUTED_GTID_SET('{gtid}', 15)") == '0',
              f'{self.name} did not catch up to {source.name}')

    def fenced(self):
        return self.sql('SELECT @@GLOBAL.read_only, @@GLOBAL.super_read_only') == '1\t1'


def switch_writer(old, new):
    # Fence first. A failed catch-up leaves both servers read-only.
    old.sql('SET GLOBAL super_read_only=ON')
    check(old.fenced() and new.fenced(), 'Both nodes must be read-only before promotion')
    new.catch_up(old)
    new.sql('SET GLOBAL super_read_only=OFF; SET GLOBAL read_only=OFF')
    check(old.fenced() and new.sql('SELECT @@GLOBAL.read_only') == '0', 'Invalid writer state')


def verify(writer, standby):
    marker = f'{writer.name}_to_{standby.name}'
    for db in DATABASES:
        writer.sql(f"USE {db}; INSERT INTO replica_probe VALUES ('{marker}')")
    # Both writers leave a locally identifiable listing in each non-Production schema.
    job_id = '901' if writer.name == 'A' else '902'
    for db in ['applyweek_dev', 'applyweek_qa']:
        writer.sql(f"""USE {db}; INSERT INTO applyweek_jobs
            VALUES ('{job_id}', JSON_OBJECT('business_title', '{marker}'), UTC_TIMESTAMP(), UTC_TIMESTAMP())""")
    standby.catch_up(writer)
    for db in DATABASES:
        query = f"SELECT COUNT(*) FROM {db}.replica_probe WHERE marker='{marker}'"
        check(writer.sql(query) == '1', f'{db} local insert failed')
        expected = '1' if db == 'login' else '0'
        check(standby.sql(query) == expected, f'{db} replication filter failed')
        if db != 'login':
            query = f"SELECT COUNT(*) FROM {db}.applyweek_jobs WHERE job_id='{job_id}'"
            check(writer.sql(query) == '1' and standby.sql(query) == '0',
                  f'{db} job escaped its source')
    check(standby.fenced(), 'Standby lost write protection')
    print(f'PASS {writer.name} -> {standby.name}. login replicated. '
          'Dev and QA remained local. Standby is read-only.', flush=True)



class LabWatchdog:
    """In this closed exercise the test runner owns every possible writer."""

    def __init__(self, active, spare):
        self.active, self.spare = active, spare
        self.misses = 0
        self.last_commit = active.sql('SELECT @@GLOBAL.gtid_executed')
        check(self.last_commit, 'No confirmed transactions')

    def poll(self):
        process = self.active.process
        if process is not None and process.poll() is None:
            # A failed query alone cannot prove the other writer is dead.
            self.last_commit = self.active.sql('SELECT @@GLOBAL.gtid_executed')
            self.misses = 0
            return False
        self.misses += 1
        if self.misses < 2:
            return False
        # This is a process handle held by our lab controller. An unreachable
        # remote host would need independent fencing before this step.
        check(self.spare.fenced(), 'Spare was writable before promotion')
        check(self.spare.sql(f"SELECT WAIT_FOR_EXECUTED_GTID_SET('{self.last_commit}', 5)") == '0',
              'Standby missing a confirmed transaction')
        self.spare.sql('SET GLOBAL super_read_only=OFF; SET GLOBAL read_only=OFF')
        self.active, self.spare = self.spare, self.active
        self.misses = 0
        return True


def rehearse_loss(active, spare):
    # No other clients write in this fixture. Save the GTID of the final write.
    monitor = LabWatchdog(active, spare)
    check(not monitor.poll(), 'Healthy partner triggered a switch')
    active.stop()
    check(not monitor.poll() and spare.fenced(), 'A single miss must not promote')
    time.sleep(.5)
    check(monitor.poll() and monitor.active is spare, 'No automatic takeover')
    spare.sql("USE login; INSERT INTO replica_probe VALUES ('after_failure')")
    spare.student('check-history-and-logout')
    active.start()
    active.wait_for_replica()
    spare.wait_for_replica()
    active.catch_up(spare)
    check(active.fenced() and not monitor.poll(), 'Returning writer must stay read-only')
    check(active.sql("SELECT COUNT(*) FROM login.replica_probe WHERE marker='after_failure'") == '1',
          'Returned partner did not receive new data')
    # Reading through loginDB would update the session, so query the protected partner directly.
    check(active.sql("""USE login;
        SELECT u.screenname, a.job_id, a.status, s.revoked_at IS NOT NULL
        FROM users u JOIN sessions s ON s.user_id=u.id
        JOIN applyweek_actions a ON a.user_id=u.id ORDER BY a.job_id""")
          == 'alex\t101\tapplied\t1\nalex\t102\tdismissed\t1',
          'History or logout missing after rejoin')
    print('PASS read-only partner received applied, dismissed and logout records.', flush=True)
    print('PASS process loss, automatic takeover and read-only rejoin with new data.', flush=True)


def run(root):
    # Copy only application code, so even error handling cannot reach the live broker.
    (root / 'logging').mkdir()
    for name in ['login.php.inc', 'planner.php.inc', 'logging/events.php']:
        shutil.copyfile(ROOT / name, root / name)
    shutil.copyfile(ROOT / 'ha/replica_student.php', root / 'replica_student.php')
    a = Node(root, 'A', 8101)
    b = Node(root, 'B', 8102)
    try:
        for node in (a, b):
            node.prepare()
            with socket.socket() as reserved:
                reserved.bind(('127.0.0.1', 0))
                node.port = reserved.getsockname()[1]
            node.start()
            check(node.fenced(), 'Node must start read-only')
        a.follow(b)
        b.follow(a)
        a.wait_for_replica()
        b.wait_for_replica()
        switch_writer(b, a)
        a.student('signup-and-save')
        verify(a, b)
        switch_writer(a, b)
        b.student('resume-and-apply')
        verify(b, a)
        rehearse_loss(b, a)
    except (RuntimeError, subprocess.SubprocessError):
        for node in (a, b):
            if node.log.is_file():
                messages = [line for line in node.log.read_text(errors='replace').splitlines()
                            if '[ERROR]' in line]
                for message in messages[-2:]:
                    print(message, file=sys.stderr)
        raise
    finally:
        for node in (a, b):
            node.stop()


def interrupted(signum, frame):
    raise KeyboardInterrupt


if __name__ == '__main__':
    if sys.argv[1:] != ['--run'] or os.geteuid() == 0:
        sys.exit('Run as a regular user with python3 ha/replica_lab.py --run')
    version = subprocess.check_output([SERVER, '--no-defaults', '--version'], text=True)
    check('8.4.' in version, 'This lab expects Ubuntu MySQL 8.4')
    os.umask(0o077)
    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGHUP, interrupted)
    with tempfile.TemporaryDirectory(prefix='aw-repl-', dir='/tmp') as temp:
        run(Path(temp))
    print('PASS both lab servers stopped and private test directories removed.')
