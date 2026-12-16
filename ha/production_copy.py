"""MySQL 8.4 replica setup. Production has one writer. The spare accepts local reads only."""
from pathlib import Path
import os
import re
import secrets
import subprocess
import time

TABLES = ['applyweek_actions', 'applyweek_jobs', 'applyweek_preferences', 'sessions', 'users']
DB = 'login'
SOURCE_ID = 1
SPARE_ID = 49002
FEED = "'aw_prod_stream'@'127.0.0.1'"
ENV = dict(PATH='/usr/sbin:/usr/bin:/sbin:/bin', LANG='C.UTF-8',
           MYSQL_HISTFILE='/dev/null', MYSQL_TEST_LOGIN_FILE='/nonexistent')


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def execute(cmd, data=None, *, step='MySQL', **kw):
    # Never include a SQL statement, credential, payload or database error text in the journal.
    result = subprocess.run(cmd, cwd='/', env=ENV, input=data, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, timeout=100, **kw)
    error = re.search(rb'ERROR ([0-9]+)', result.stderr)
    require(result.returncode == 0, step+' failed'+(' (MySQL '+error[1].decode()+')' if error else ''))
    return result.stdout


def secret():
    return 'Aw8!' + secrets.token_hex(13)


class Database:
    def __init__(self, sock, config=None):
        self.sock = Path(sock)
        self.config = config

    def command(self, tool):
        config = '--defaults-file='+str(self.config) if self.config else '--no-defaults'
        return [tool, config, '--protocol=socket', '--socket='+str(self.sock), '--user=root',
                '--default-character-set=utf8mb4']

    def sql(self, statement):
        cmd = self.command('mysql') + ['--batch', '--skip-column-names', '--raw', '--connect-timeout=3']
        return execute(cmd, (statement+'\n').encode()).decode().strip()

    def export(self, seed=False):
        cmd = self.command('mysqldump') + [
            '--single-transaction', '--quick', '--set-gtid-purged=OFF', '--no-tablespaces',
            '--hex-blob', '--order-by-primary', '--skip-extended-insert', '--skip-comments',
            '--skip-dump-date', '--skip-triggers', '--skip-add-drop-table']
        cmd += ['--source-data=2'] if seed else ['--no-create-info']
        return execute(cmd + [DB] + TABLES, step='Production export')

    def rows(self):
        return [line for line in self.export().splitlines() if line.startswith(b'INSERT INTO ')]

    def wait(self):
        for _ in range(160):
            if self.sock.is_socket():
                try:
                    if self.sql('SELECT 1') == '1':
                        return
                except RuntimeError:
                    pass
            time.sleep(.25)
        raise RuntimeError('Local MySQL socket did not become ready')


def coordinates(seed):
    # Accept only the commented coordinates emitted by mysqldump in file-position mode.
    match = re.findall(rb"(?m)^-- CHANGE REPLICATION SOURCE TO SOURCE_LOG_FILE='([a-zA-Z0-9_.-]+)', SOURCE_LOG_POS=([0-9]+);", seed)
    require(len(match) == 1, 'Missing consistent starting coordinates')
    return match[0][0].decode(), int(match[0][1])


def check_source(primary):
    flags = primary.sql("SELECT @@server_id,@@log_bin,@@gtid_mode,@@binlog_format,@@read_only,@@bind_address")
    require(flags.split() == [str(SOURCE_ID),'1','OFF','ROW','0','127.0.0.1'], 'Unexpected primary settings')
    tables = primary.sql("SELECT table_name FROM information_schema.tables WHERE table_schema='login' AND engine='InnoDB' ORDER BY table_name")
    require(tables.split() == TABLES and primary.sql('SHOW TABLES FROM login').split() == TABLES,
            'Check the five Production tables before creating a replica')
    for view, field in [('triggers','trigger_schema'),('routines','routine_schema'),('events','event_schema')]:
        require(primary.sql(f"SELECT COUNT(*) FROM information_schema.{view} WHERE {field}='login'") == '0',
                'Review unexpected Production schema objects')
    require(primary.sql("SELECT COUNT(*) FROM performance_schema.replication_connection_configuration") == '0',
            'The designated source already follows a different server')
    require(primary.sql("SELECT COUNT(*) FROM mysql.user WHERE user='aw_prod_stream'") == '0',
            'A replication account already exists. Use the status check.')
    size = primary.sql("SELECT SUM(data_length+index_length) FROM information_schema.tables WHERE table_schema='login'")
    require(0 < int(size) < 32*1024*1024, 'Check the classroom database size')
    collation = primary.sql("SELECT DEFAULT_COLLATION_NAME FROM information_schema.schemata WHERE schema_name='login'")
    require(re.fullmatch('utf8mb4_[a-zA-Z0-9_]+', collation), 'Review the character set')
    return collation


def status(spare):
    cmd = spare.command('mysql') + ['--batch', '--raw']
    rows = execute(cmd, b'SHOW REPLICA STATUS\\G\n', step='Read replication state').decode()
    return dict(line.strip().split(': ', 1) for line in rows.splitlines() if ': ' in line.strip())


def verify(primary, spare, compare=False):
    require(primary.sql('SELECT @@server_id,@@read_only').split() == [str(SOURCE_ID),'0'],
            'Unexpected primary role')
    flags = spare.sql("SELECT @@server_id,@@read_only,@@super_read_only,@@skip_networking")
    require(flags.split() == [str(SPARE_ID),'1','1','1'], 'Spare must be a socket-only read-only server')
    current = primary.sql('SHOW BINARY LOG STATUS').split()
    require(len(current)>=2 and re.fullmatch('[A-Za-z0-9_.-]+',current[0]) and current[1].isdigit(), 'Check binary log position')
    for _ in range(50):
        info = status(spare)
        if info.get('Replica_IO_Running') == 'Yes' and info.get('Replica_SQL_Running') == 'Yes':
            break
        time.sleep(.3)
    else:
        raise RuntimeError('Replication threads unavailable. Error numbers '+str(
            [info.get(name,'unknown') for name in ['Last_IO_Errno','Last_SQL_Errno']]))
    require(spare.sql('SELECT COUNT(*) FROM performance_schema.replication_connection_configuration') == '1',
            'Standby must have exactly one source')
    expected = {'Source_User':'aw_prod_stream', 'Source_Port':primary.sql('SELECT @@port'),
                'Source_Host':'127.0.0.1', 'Source_Server_Id':str(SOURCE_ID),
                'Source_UUID':primary.sql('SELECT @@server_uuid'), 'Source_SSL_Allowed':'Yes',
                'Replicate_Do_DB':'login', 'Replicate_Wild_Do_Table':'login.%',
                'Last_IO_Errno':'0','Last_SQL_Errno':'0'}
    for key, value in expected.items():
        require(info.get(key)==value, 'Check replication property '+key)
    result = spare.sql(f"SELECT SOURCE_POS_WAIT('{current[0]}',{current[1]},10)")
    require(result.isdigit(), 'Spare has not reached the primary checkpoint')
    schemas = spare.sql("SELECT schema_name FROM information_schema.schemata WHERE schema_name NOT IN ('mysql','sys','information_schema','performance_schema')")
    require(schemas == DB and spare.sql('SHOW TABLES FROM login').split() == TABLES,
            'Unexpected database or table on standby')
    if compare:
        for _ in range(3):
            if primary.rows() == spare.rows():
                break
            time.sleep(1)
        else:
            raise RuntimeError('Production changed during comparison or the rows differ')
        print('PASS all five Production tables match in primary key order')
    print('PASS login only, no Dev or QA schema. I/O and SQL running. TLS enabled.')
    print('PASS read-only, Unix socket only. Applied through', current[0], current[1])


def seed_spare(primary, spare, ca_path, collation):
    require(spare.sql('SELECT @@server_id,@@skip_networking,@@super_read_only').split() == [str(SPARE_ID),'1','1'],
            'Bootstrap requires an isolated, fenced standby')
    require(spare.sql("SHOW DATABASES LIKE 'login'") == '', 'Refusing to replace an existing copy')
    require(primary.sql('SELECT @@server_uuid') != spare.sql('SELECT @@server_uuid'), 'Duplicate UUID')
    port = int(primary.sql('SELECT @@port'))
    ca_path = str(ca_path)
    require(re.fullmatch('/[A-Za-z0-9_./-]+', ca_path), 'Invalid CA path')
    feed = secret()
    primary.sql(f"CREATE USER {FEED} IDENTIFIED BY '{feed}' REQUIRE SSL WITH MAX_USER_CONNECTIONS 2;")
    try:
        primary.sql(f"GRANT REPLICATION SLAVE ON *.* TO {FEED}")
        # The consistent dump includes both the five tables and the exact binary log coordinate.
        seed = primary.export(seed=True)
        file, offset = coordinates(seed)
        try:
            spare.sql("SET GLOBAL super_read_only=OFF; SET GLOBAL read_only=OFF; "
                      f"CREATE DATABASE login CHARACTER SET utf8mb4 COLLATE {collation}")
            execute(spare.command('mysql')+['--binary-mode','login'], seed, step='Import into empty standby')
        finally:
            spare.sql('SET GLOBAL super_read_only=ON')
        spare.sql(f"""CHANGE REPLICATION SOURCE TO SOURCE_HOST='127.0.0.1',SOURCE_PORT={port},
            SOURCE_USER='aw_prod_stream',SOURCE_PASSWORD='{feed}', SOURCE_SSL=1,
            SOURCE_SSL_CA='{ca_path}',SOURCE_CONNECT_RETRY=5,SOURCE_RETRY_COUNT=86400,SOURCE_HEARTBEAT_PERIOD=2,
            SOURCE_LOG_FILE='{file}',SOURCE_LOG_POS={offset},SOURCE_AUTO_POSITION=0;
            START REPLICA;""")
        verify(primary,spare,True)
    except BaseException:
        # Never edit an existing replication user. Only revoke this attempt's dedicated feed.
        try:
            spare.sql("STOP REPLICA")
        finally:
            primary.sql(f"DROP USER {FEED}")
        raise


def live_databases():
    return (Database('/run/mysqld/mysqld.sock'),
            Database('/run/applyweek-hsb/mysql.sock', Path('/etc/applyweek-hsb/client.cnf')))


if __name__ == '__main__':
    import sys
    import socket
    if (os.geteuid() != 0 or socket.gethostname().split('.')[0] != 'it490server2'
            or sys.argv[1:] not in (['--health'], ['--compare'])):
        sys.exit('Use --health or --compare as an administrator on Server 2.')
    try:
        verify(*live_databases(), compare=sys.argv[1] == '--compare')
    except RuntimeError as error:
        sys.exit('FAIL '+str(error))
    except Exception:
        sys.exit('FAIL check the private services and local sockets')
