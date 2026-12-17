"""Prepare Server 3 to follow Production and run read-only PHP checks. No change of writer."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import resource
import secrets
import shutil
import signal
import socket
import stat
import sys
import tempfile
import time


HERE = Path(__file__).resolve().parent
ETC = Path('/etc/applyweek-receiver')
HELPER_HASH = '7b39f9bb63a5c44afb0f35e4d1f841fa11917b5a11d95053d6c22007f349c578'
CONF = ETC / 'receiver.cnf'
SAVED = ETC / 'before-standby.cnf'
UNITS = Path('/etc/systemd/system')
DROP = UNITS / 'applyweek-receiver.service.d/60-standby.conf'
WORKER = 'applyweek-standby-worker'
SERVICE = WORKER+'.service'
APP = Path('/opt')/WORKER
READY = Path('/run')/WORKER/'ready.json'
SETUP = 'applyweek-standby-grants'
PRIVATE = Path('/run')/SETUP/'mysql.sock'
FILES = ['path.inc', 'get_host_info.inc', 'rabbitMQLib.inc', 'login.php.inc',
         'planner.php.inc', 'logging/events.php', 'testRabbitMQServer.php']
LOG = """log-bin=s3-bin
log-replica-updates=ON
sync-binlog=1
binlog-expire-logs-seconds=604800
max-binlog-size=8M"""
SOCKET_ACCESS = """[Service]
RuntimeDirectoryMode=0710
ExecStartPost=/usr/bin/python3 -IB /etc/applyweek-receiver/socket_access.py
"""
READER = 'aw_s3_probe'
WRITER = 'aw_s3_app'
ACCOUNTS = f"SELECT user,host,account_locked FROM mysql.user WHERE user IN ('{READER}','{WRITER}') ORDER BY user"
EXPECTED = [[WRITER, 'localhost', 'Y'], [READER, 'localhost', 'N']]
COLUMNS = {'users':'id', 'sessions':'id', 'applyweek_jobs':'first_collected_at',
           'applyweek_preferences':'career_level,keywords', 'applyweek_actions':'week_start,status'}
WRITE = {'users':'SELECT, INSERT', 'sessions':'SELECT, INSERT, UPDATE',
         'applyweek_jobs':'SELECT, INSERT, UPDATE', 'applyweek_preferences':'SELECT, INSERT, UPDATE',
         'applyweek_actions':'SELECT, INSERT, UPDATE, DELETE'}


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def replace(path, text, mode=0o644):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(text.encode() if isinstance(text,str) else text)
        os.fchmod(f.fileno(),mode)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name,path)


def helper():
    source = ETC/'receiver.py'
    require(source.lstat().st_uid==0 and not source.is_symlink() and
            hashlib.sha256(source.read_bytes()).hexdigest()==HELPER_HASH,
            'Check installed private receiver helper')
    sys.path.insert(0,str(ETC))
    import receiver
    return receiver


def candidate(text):
    # Retain the original TLS identity, socket, table filters and read-only startup.
    for option in ['server-id=49003','skip-networking','super-read-only=ON','skip-log-bin',
                   'replicate-do-db=login','replicate-wild-do-table=login.%']:
        require(text.splitlines().count(option)==1, 'Unexpected receiver configuration')
    require(not re.search(r'(?m)^log[-_]bin\s*=',text),'Existing binary log option')
    return text.replace('\nskip-log-bin\n','\n'+LOG+'\n')


def credentials(r, filename, user):
    # Only the service-specific read credential is passed to the systemd worker.
    folder = r.VAULT/'standby'
    folder.mkdir(exist_ok=True,mode=0o700)
    require(folder.lstat().st_uid==0 and not folder.is_symlink() and
            stat.S_IMODE(folder.stat().st_mode)==0o700,'Check encrypted credential directory')
    path = folder/filename
    if not path.exists():
        r.new(path,f'user={user}\npassword={secrets.token_hex(24)}\ndatabase=login\nsocket={r.SOCKET}\n')
    require(path.lstat().st_uid==0 and not path.is_symlink() and
            stat.S_IMODE(path.stat().st_mode)==0o600,'Unexpected credential owner or mode')
    fields = dict(line.split('=',1) for line in path.read_text().splitlines())
    require(fields.get('user')==user and fields.get('socket')==r.SOCKET and
            fields.get('database')=='login' and re.fullmatch('[0-9a-f]{48}',fields.get('password','')),
            'Check standby credential format')
    return fields['password']


def account_sql(reader,writer):
    require(all(re.fullmatch('[0-9a-f]{48}',key) for key in (reader,writer)), 'Invalid generated password')
    # Used only in a short-lived private server with replication stopped and read_only ON.
    statements = ['SET SESSION sql_log_bin=0', 'SET GLOBAL super_read_only=OFF',
        f"CREATE USER IF NOT EXISTS '{READER}'@'localhost' IDENTIFIED BY '{reader}' WITH MAX_USER_CONNECTIONS 2",
        f"CREATE USER IF NOT EXISTS '{WRITER}'@'localhost' IDENTIFIED BY '{writer}' ACCOUNT LOCK"]
    for table,columns in COLUMNS.items():
        statements.append(f"GRANT SELECT ({columns}) ON login.{table} TO '{READER}'@'localhost'")
        statements.append(f"GRANT {WRITE[table]} ON login.{table} TO '{WRITER}'@'localhost'")
    return ';\n'.join(statements+['SET GLOBAL super_read_only=ON;'])


def private_query(r,query):
    return r.command(r.BIN/'bin/mysql','--defaults-file='+str(r.STORE/'admin.cnf'),'--user=root',
            '--protocol=socket','--socket='+str(PRIVATE),'--batch','--skip-column-names',
            '--connect-timeout=3',data=(query+'\n').encode(),user=r.NAME,
            step='Private service account setup').decode().strip()


def setup_users(r,sql):
    # Production is still running on Server 2. The normal receiver is stopped cleanly.
    # This instance has no outside connections, application users, queue or replication threads.
    unit = SETUP+'.service'
    props = ['User='+r.NAME,'Group='+r.NAME,'PrivateNetwork=yes','IPAddressDeny=any',
             'RuntimeDirectory='+SETUP,'RuntimeDirectoryMode=0700','LimitCORE=0','UMask=0077',
             'PrivateTmp=yes','ProtectHome=yes','NoNewPrivileges=yes','ProtectSystem=strict',
             'ReadWritePaths='+str(r.STORE),'MemoryMax=600M','MemorySwapMax=0','RuntimeMaxSec=150',
             'TimeoutStopSec=90','Environment=LD_LIBRARY_PATH='+r.LIBS]
    require(not PRIVATE.parent.exists() and not Path(r.SOCKET).exists(), 'Check stopped receiver sockets')
    r.command('systemd-run','--quiet','--collect','--service-type=exec','--unit='+unit,
              *['--property='+s for s in props],r.BIN/'sbin/mysqld','--defaults-file='+str(CONF),
              '--socket='+str(PRIVATE),'--pid-file='+str(PRIVATE.parent/'mysql.pid'),
              '--skip-replica-start','--skip-networking','--mysqlx=OFF',
              '--read-only=ON','--super-read-only=ON',step='Start isolated grants server')
    try:
        for _ in range(120):
            if PRIVATE.is_socket():
                try:
                    if private_query(r,'SELECT 1')=='1':
                        break
                except RuntimeError:
                    pass
            time.sleep(.25)
        else:
            raise RuntimeError('Isolated grants socket unavailable')
        require(stat.S_IMODE(PRIVATE.parent.stat().st_mode)==0o700, 'Check grants socket isolation')
        flags=private_query(r,'SELECT @@server_id, @@socket, @@read_only, @@super_read_only, @@skip_networking')
        require(flags.split()==['49003',str(PRIVATE),'1','1','1'],'Wrong grants server')
        state=private_query(r,"SELECT COUNT(*) FROM performance_schema.replication_connection_status "
                            "WHERE SERVICE_STATE='ON' UNION ALL SELECT COUNT(*) FROM "
                            "performance_schema.replication_applier_status WHERE SERVICE_STATE='ON'")
        require(state.split()==['0','0'],'Replication must be idle on the grants socket')
        try:
            private_query(r,sql)
        finally:
            private_query(r,'SET GLOBAL super_read_only=ON')
        require(private_query(r,'SELECT @@read_only, @@super_read_only').split()==['1','1'],
                'Check private read-only flags')
    finally:
        r.systemctl('stop',unit)


def read_health(r):
    r.mounted()
    r.status(attempts=25)
    for _ in range(20):
        state=r.state()
        if (state.get('Seconds_Behind_Source')=='0' and state.get('Replica_IO_Running')=='Yes'
                and state.get('Replica_SQL_Running')=='Yes'):
            return state['Relay_Source_Log_File'], int(state['Exec_Source_Log_Pos'])
        time.sleep(1)
    raise RuntimeError('Wait for receiver to catch up')


def verify_accounts(r):
    data=[line.split() for line in r.mysql(ACCOUNTS).splitlines()]
    require(data==EXPECTED, 'Check standby service users and writer lock')
    grants=r.mysql(f"SHOW GRANTS FOR '{READER}'@'localhost'").splitlines()
    require(len(grants)==6 and all(g.startswith(('GRANT USAGE ON *.* TO ', 'GRANT SELECT (')) and
            'GRANT OPTION' not in g for g in grants), 'Check read-only probe grants')


def verify_logging(r):
    flags=r.mysql('SELECT @@server_id,@@super_read_only,@@skip_networking,@@log_bin,'
                  '@@log_replica_updates,@@binlog_format,@@sync_binlog').split()
    require(flags==['49003','1','1','1','1','ROW','1'],'Check receiver role and binary log options')
    file,pos=r.mysql('SHOW BINARY LOG STATUS').split()[:2]
    require(re.fullmatch(r's3-bin\.\d{6,}',file) and pos.isdigit(),'Missing receiver binary log')
    require(stat.S_IMODE(Path(r.SOCKET).stat().st_mode)==0o660,'Check private socket mode')
    verify_accounts(r)


def prepare_database(r):
    r.systemctl('is-active','--quiet',r.TIMER)
    before=read_health(r)
    require(shutil.disk_usage(r.VAULT).free>768*1024**2,'Check encrypted volume capacity')
    if SAVED.exists():
        previous=SAVED.read_text()
        if CONF.read_text()==candidate(previous):
            verify_logging(r)
            return
        require(CONF.read_text()==previous, 'Unexpected receiver config change')
    else:
        require(not r.mysql(ACCOUNTS),'Check pre-existing local service accounts')
        previous=CONF.read_text()
        candidate(previous)
        replace(SAVED,previous,0o600)
    require(not DROP.exists(), 'Review existing receiver service drop-in')
    sql=account_sql(credentials(r,'read.ini',READER), credentials(r,'writer.ini',WRITER))
    print('PASS receiver healthy. Preparing private service accounts on Server 3.',flush=True)
    try:
        r.systemctl('stop',r.TIMER,r.PROBE)
        r.systemctl('stop',r.SERVICE)
        setup_users(r,sql)
        replace(CONF,candidate(previous))
        DROP.parent.mkdir(mode=0o755,exist_ok=True)
        replace(DROP,SOCKET_ACCESS)
        r.systemctl('daemon-reload')
        r.start()
        r.status(*before,attempts=25)
        verify_logging(r)
        read_health(r)
    except BaseException:
        # Restore the original receiver settings. Retain all data, keys and data files.
        for sig in (signal.SIGTERM,signal.SIGHUP,signal.SIGINT):
            signal.signal(sig,signal.SIG_IGN)
        r.systemctl('stop',r.SERVICE)
        replace(CONF,previous)
        DROP.unlink(missing_ok=True)
        r.systemctl('daemon-reload')
        r.systemctl('reset-failed',r.SERVICE)
        r.start()
        r.status(*before,attempts=25)
        print('RESTORED original Server 3 receiver settings.',flush=True)
        raise
    finally:
        r.systemctl('start',r.TIMER)
        r.systemctl('start',r.PROBE)
    print('PASS receiver caught up over TLS with binary logging enabled and local writer locked.',flush=True)


def stage_worker(r):
    source=HERE.parents[2]
    require((source/'deploy/continuous/receiver.py').read_bytes()==(ETC/'receiver.py').read_bytes(),
            'Review staged receiver revision')
    test='exit(extension_loaded("mysqli") && extension_loaded("amqp") ? 0 : 1);'
    r.command('/usr/bin/php','-r',test,step='Check PHP mysqli and AMQP extensions')
    try:
        account=pwd.getpwnam(WORKER)
    except KeyError:
        r.command('useradd','--system','--user-group','--no-create-home','--home-dir',APP,
                  '--shell','/usr/sbin/nologin',WORKER,step='Create standby worker identity')
        account=pwd.getpwnam(WORKER)
    require(account.pw_dir==str(APP) and account.pw_shell=='/usr/sbin/nologin',
            'Unexpected existing standby service identity')
    APP.mkdir(exist_ok=True)
    require(not APP.is_symlink() and APP.stat().st_uid==0,'Check standby code ownership')
    APP.chmod(0o755)
    (APP/'logging').mkdir(exist_ok=True)
    require(not (APP/'logging').is_symlink(),'Check standby logging folder')
    (APP/'logging').chmod(0o755)
    for filename in FILES+['worker.php']:
        path=(HERE if filename=='worker.php' else source)/filename
        require(not path.is_symlink() and path.is_file(), 'Check staging files')
        replace(APP/filename,path.read_bytes())
        r.command('/usr/bin/php','-l',APP/filename,user=WORKER,step='Lint '+filename)
    replace(ETC/'socket_access.py',(HERE/'socket_access.py').read_bytes())
    replace(ETC/'standby.py',Path(__file__).read_bytes(),0o600)
    replace(UNITS/SERVICE,(HERE/SERVICE).read_bytes())
    r.command('systemd-analyze','verify',UNITS/SERVICE,step='Check standby service')
    r.systemctl('daemon-reload')


def check_status(r):
    read_health(r)
    verify_logging(r)
    for unit in (r.SERVICE,r.TIMER,SERVICE):
        r.systemctl('is-active','--quiet',unit)
        r.systemctl('is-enabled','--quiet',unit)
    for _ in range(15):
        if READY.is_file() and not READY.is_symlink():
            state=json.loads(READY.read_text())
            if (state.get('ok') is True and state.get('time') and 0<=time.time()-state['time']<25
                    and state.get('role')=='standby' and state.get('consuming') is False
                    and state.get('database_id')==49003 and state.get('planner_ready') is True):
                print('PASS standby PHP dispatcher read the planner and jobs. No queue consumption.')
                print('PASS Server 3 read-only, TLS, binary logs enabled, standby writer locked.')
                return
        time.sleep(1)
    raise RuntimeError('Check standby worker readiness. The receiver is still read-only.')


def interrupted(*_):
    raise RuntimeError('Interrupted during standby setup')


def main(args):
    require(os.geteuid()==0 and socket.gethostname()=='it490server3','Use sudo on Server 3')
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    r=helper()
    with open('/run/applyweek-receiver.lock','a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if args==['status']:
            check_status(r)
            return
        require(args==['prepare'] and os.environ.get('SUDO_USER')=='aidens',
                'Use sudo as aidens with prepare or status')
        for sig in (signal.SIGHUP,signal.SIGINT,signal.SIGTERM):
            signal.signal(sig,interrupted)
        r.mounted()
        require((r.ROOT/'initialized').read_text().strip()=='login','Complete the Production import first')
        stage_worker(r)
        prepare_database(r)
        r.systemctl('enable',SERVICE)
        r.systemctl('restart',SERVICE)
        check_status(r)


if __name__=='__main__':
    try:
        main(sys.argv[1:])
    except RuntimeError as error:
        sys.exit('STOP '+str(error))
    except Exception as error:
        sys.exit('STOP '+type(error).__name__+' during standby preparation. Check receiver and worker status.')
