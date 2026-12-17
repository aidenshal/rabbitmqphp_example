"""One controlled move of Production to a dedicated MySQL instance on Server 2."""
import base64
from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import ipaddress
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
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE if HERE == Path('/etc/applyweek-hsb') else ROOT / 'ha'))
from production_copy import (Database, live_databases, verify, execute, require, TABLES,
                             coordinates, ENV)

USER = 'aiden_shal'
HOME = Path('/home') / USER
APP = HOME / 'git/applyweek-integration/config/private/database.ini'
ETC = Path('/etc/applyweek-hsb')
CONF = ETC / 'standby.conf'
STORE = Path('/var/lib/applyweek-hsb/production')
WORK = Path('/var/backups/applyweek/production-move')
READY = Path('/var/lib/applyweek-primary-ready')
SERVICE = 'applyweek-hsb.service'
TIMER = 'applyweek-hsb-check.timer'
WORKER = 'applyweek-backend.service'
DROP = Path('/etc/systemd/system') / (SERVICE+'.d/80-dedicated.conf')
WORKER_UNIT = Path('/etc/systemd/system') / WORKER
PUBLIC_CA = HOME / '.applyweek-source-ca.pem'
OLD_FEED = "'aw_prod_stream'@'127.0.0.1'"
SERVER, PEER, PORT = '100.103.127.97', '100.95.194.75', 3312
OLD, NEW = live_databases()
REQUEST = HOME / '.applyweek-native.packet'
ACCOUNT = "'aw_prod_app'@'localhost'"
FEED = "'aw_s3_stream'@'"+PEER+"'"
APP_PRIVS = {'users':'SELECT, INSERT','sessions':'SELECT, INSERT, UPDATE',
             'applyweek_jobs':'SELECT, INSERT, UPDATE','applyweek_preferences':'SELECT, INSERT, UPDATE',
             'applyweek_actions':'SELECT, INSERT, UPDATE, DELETE'}


def say(msg):
    print(msg, flush=True)


def identity(name):
    account = pwd.getpwnam(name)
    return dict(user=account.pw_uid, group=account.pw_gid, extra_groups=[])


def system(*args):
    return execute(['systemctl',*args],step='systemctl '+' '.join(args)).decode().strip()


def atomic(path, data, mode=0o600, owner='root'):
    """Avoid partial settings and never follow a destination symlink."""
    account = pwd.getpwnam(owner)
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as tmp:
        tmp.write(data if isinstance(data,bytes) else data.encode())
        os.fchmod(tmp.fileno(),mode)
        os.fchown(tmp.fileno(),account.pw_uid,account.pw_gid)
        tmp.flush()
        os.fsync(tmp.fileno())
    os.replace(tmp.name,path)


def new_config(online):
    # No secondary schemas, listener or copied relay logs from the old receiver.
    common = f"""[mysqld]
datadir={STORE}
socket=/run/applyweek-hsb/mysql.sock
pid-file=/run/applyweek-hsb/mysql.pid
server-id=49002
mysqlx=OFF
skip-name-resolve
local-infile=OFF
secure-file-priv=NULL
event-scheduler=OFF
require-secure-transport=ON
log-bin=prod-bin
binlog-expire-logs-seconds=604800
max-binlog-size=32M
sync-binlog=1
innodb-flush-log-at-trx-commit=1
innodb-buffer-pool-size=48M
innodb-log-buffer-size=4M
innodb-redo-log-capacity=32M
max-connections=14
table-open-cache=64
"""
    if not online:
        return common+'skip-networking\n'
    return common+f"""bind-address={SERVER}
port={PORT}
ssl-ca={STORE}/replica-ca.pem
ssl-cert={STORE}/replica-cert.pem
ssl-key={STORE}/replica-key.pem
"""


def certificate():
    # Private one-purpose CA. Its signing key exists only for this invocation.
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    now = datetime.now(timezone.utc)
    def key():
        return rsa.generate_private_key(public_exponent=65537,key_size=3072)
    def name(cn):
        return x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME,cn)])
    ca, server = key(), key()
    issuer = name('ApplyWeek Production stream CA')
    def build(k, subject, is_ca):
        builder = (x509.CertificateBuilder().subject_name(subject).issuer_name(issuer)
                   .public_key(k.public_key()).serial_number(x509.random_serial_number())
                   .not_valid_before(now-timedelta(minutes=10)).not_valid_after(now+timedelta(days=730))
                   .add_extension(x509.BasicConstraints(ca=is_ca,path_length=0 if is_ca else None),True))
        if not is_ca:
            builder = builder.add_extension(x509.SubjectAlternativeName(
                [x509.IPAddress(ipaddress.ip_address(SERVER))]),False).add_extension(
                    x509.ExtendedKeyUsage([x509.ExtendedKeyUsageOID.SERVER_AUTH]),False)
        return builder.sign(ca,hashes.SHA256()).public_bytes(serialization.Encoding.PEM)
    atomic(STORE/'replica-ca.pem',build(ca,issuer,True),owner='applyweek-hsb')
    atomic(STORE/'replica-cert.pem',build(server,name(SERVER),False),owner='applyweek-hsb')
    atomic(STORE/'replica-key.pem',server.private_bytes(serialization.Encoding.PEM,
           serialization.PrivateFormat.PKCS8,serialization.NoEncryption()),owner='applyweek-hsb')


def verify_primary():
    NEW.wait()
    flags = NEW.sql('SELECT @@server_id,@@log_bin,@@gtid_mode,@@binlog_format,@@read_only,'
                    '@@bind_address,@@port,@@require_secure_transport,@@datadir')
    require(flags.split()==['49002','1','OFF','ROW','0',SERVER,str(PORT),'1',str(STORE)+'/'],
            'Check dedicated primary settings')
    require(NEW.sql("SHOW GLOBAL STATUS LIKE 'Ssl_server_not_after'").split()[0:1]==['Ssl_server_not_after'],
            'Missing source certificate')
    require(NEW.sql("SELECT COUNT(*) FROM performance_schema.replication_connection_configuration")=='0',
            'New primary cannot receive from the shared server')
    require(NEW.sql("SELECT CONCAT(user,'@',host) FROM mysql.user WHERE host <> 'localhost'") ==
            'aw_s3_stream@'+PEER, 'Only the pinned receiver may connect remotely')
    require(NEW.sql("SELECT ssl_type FROM mysql.user WHERE user='aw_s3_stream'")=='ANY',
            'Replication must require TLS')
    require(NEW.sql("SELECT schema_name FROM information_schema.schemata WHERE schema_name NOT IN "
                    "('mysql','sys','information_schema','performance_schema')")=='login',
            'Unexpected application database')


def config_test():
    # Mirror the live PHP worker's local-only socket connection. No incoming request required.
    code = """
    mysqli_report(MYSQLI_REPORT_ERROR|MYSQLI_REPORT_STRICT);
    $c = parse_ini_file($argv[1],false,INI_SCANNER_RAW);
    $db = new mysqli('localhost',$c['user'],$c['password'],$c['database'],0,$c['socket']);
    $db->begin_transaction(MYSQLI_TRANS_START_READ_ONLY);
    $r = $db->query('SELECT @@server_id,DATABASE(),CURRENT_USER()')->fetch_row();
    if ($r!==['49002','login','aw_prod_app@localhost']) exit(2);
    foreach (['users','sessions','applyweek_jobs','applyweek_actions','applyweek_preferences'] as $t) {
        $db->query('SELECT * FROM '.$t.' LIMIT 0');
    }
    if (!$db->query('SELECT 1 FROM applyweek_jobs LIMIT 1')->num_rows) exit(3);
    $db->rollback();
    echo 'ok';
    """
    require(execute(['/usr/bin/php','-d','display_errors=0','-d','log_errors=0','-r',code,str(APP)],
                    step='PHP database check',**identity(USER))==b'ok','App connection rejected')


def backup_before_changes(key):
    for path in (WORK,READY,STORE,DROP,REQUEST,PUBLIC_CA):
        require(not os.path.lexists(path),'An earlier move exists. Check '+str(path))
    require(CONF.read_bytes()==(ROOT/'deploy/db/standby.conf').read_bytes(),'Unexpected live receiver file')
    require((ETC/'production_copy.py').read_bytes()==(ROOT/'ha/production_copy.py').read_bytes(),
            'Review the installed database helper')
    require(Path('/etc/apparmor.d/applyweek-hsb').read_bytes()==
            (ROOT/'deploy/db/standby-apparmor.conf').read_bytes(),'Unexpected MySQL profile')
    require(APP.is_file() and not APP.is_symlink() and APP.stat().st_uid==pwd.getpwnam(USER).pw_uid,
            'Check Production app configuration')
    require(shutil.disk_usage('/var/lib').free>2*1024**3,'Need 2 GiB free')
    require(int(Path('/proc/meminfo').read_text().split('MemAvailable:')[1].split()[0])>300*1024,
            'Check available memory')
    for unit in ['mysql.service',WORKER,SERVICE,TIMER]:
        system('is-active',unit)
    wd=Path(system('show',WORKER,'-p','WorkingDirectory','--value'))
    require((wd/'config/private/database.ini').samefile(APP) and
            (wd/'login.php.inc').read_bytes()==(ROOT/'login.php.inc').read_bytes(),'Check live worker path')
    require(execute(['tailscale','ip','-4']).decode().strip()==SERVER,'Unexpected private address')
    require(not execute(['ss','-ltnH','sport = :3312']).strip(),'Port in use')
    verify(OLD,NEW,compare=True)
    require(OLD.sql('SELECT @@server_id,@@read_only').split()==['1','0'],'Original role changed')
    require(OLD.sql("SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='login' AND engine='InnoDB'")=='5',
            'Need five InnoDB tables')
    for name,field in [('triggers','trigger_schema'),('routines','routine_schema'),('events','event_schema')]:
        require(OLD.sql(f"SELECT COUNT(*) FROM information_schema.{name} WHERE {field}='login'")=='0',
                'Review unexpected schema objects')
    WORK.mkdir(mode=0o700,parents=True)
    atomic(WORK/'original.ini',APP.read_bytes())
    atomic(WORK/'standby.conf',CONF.read_bytes())
    atomic(WORK/'before.sql',dump_original())
    atomic(WORK/'public.hex',key+'\n')
    say('PASS existing local replica comparison and private backup. Current writer unchanged.')


def dump_original():
    # Consistent logical export without a global lock on the shared server.
    return execute(OLD.command('mysqldump')+['--single-transaction','--quick','--set-gtid-purged=OFF',
        '--no-tablespaces','--hex-blob','--order-by-primary','--skip-extended-insert','--skip-comments',
        '--skip-dump-date','--skip-triggers','--skip-add-drop-table','login',*TABLES],step='Original backup')


def reset_original():
    # Allowed only before the worker has been released onto the new database.
    require(not READY.exists(),'Production is live. Never discard newer writes by reverting its pointer.')
    if (WORK/'original.ini').exists() and APP.read_bytes()!=(WORK/'original.ini').read_bytes():
        atomic(APP,(WORK/'original.ini').read_bytes(),owner=USER)
    if (WORK/'writer').exists():
        lock_old(False)
    if (WORK/'worker.service').exists():
        atomic(WORKER_UNIT,(WORK/'worker.service').read_bytes(),0o644)
        system('daemon-reload')
    system('start',WORKER)
    system('stop',SERVICE)
    atomic(CONF,(WORK/'standby.conf').read_bytes(),0o644)
    DROP.unlink(missing_ok=True)
    PUBLIC_CA.unlink(missing_ok=True)
    failed = '.stopped-'+str(time.time_ns())
    if STORE.exists():
        STORE.rename(STORE.with_name(STORE.name+failed))
    WORK.rename(WORK.with_name(WORK.name+failed))
    system('daemon-reload')
    system('reset-failed',SERVICE)
    system('start',SERVICE)
    NEW.wait()
    system('enable','--now',TIMER)
    verify(OLD,NEW)
    say('RESTORED original Production worker and original local receiver.')


def configure_primary():
    system('disable','--now',TIMER)
    system('stop','applyweek-hsb-check.service')
    system('stop',SERVICE)
    run_as=identity('applyweek-hsb')
    STORE.mkdir(mode=0o700)
    os.chown(STORE,run_as['user'],run_as['group'])
    execute(['/usr/bin/aa-exec','-p','applyweek-hsb','--','/usr/sbin/mysqld','--no-defaults',
             '--initialize-insecure','--datadir='+str(STORE),'--skip-networking','--mysqlx=OFF',
             '--skip-log-bin','--innodb-buffer-pool-size=48M','--innodb-log-buffer-size=4M',
             '--innodb-redo-log-capacity=32M'],step='Initialize fresh primary',**run_as)
    atomic(CONF,new_config(False),0o644)
    system('start',SERVICE)
    first=Database(NEW.sock)
    first.wait()
    require(first.sql('SELECT @@datadir,@@skip_networking').split()==[str(STORE)+'/', '1'],
            'New socket identity mismatch')
    password=(ETC/'client.cnf').read_text().split('password=',1)[1].strip()
    require(re.fullmatch('Aw8![a-f0-9]{26}',password),'Check private administrator format')
    stream,app=secrets.token_hex(15),secrets.token_hex(24)
    atomic(WORK/'stream',stream)
    atomic(WORK/'candidate.ini',f'user=aw_prod_app\npassword={app}\ndatabase=login\nsocket={NEW.sock}\n')
    first.sql(f"SET SESSION sql_log_bin=0; ALTER USER 'root'@'localhost' IDENTIFIED BY '{password}'")
    collation=OLD.sql("SELECT DEFAULT_COLLATION_NAME FROM information_schema.schemata WHERE schema_name='login'")
    require(re.fullmatch(r'utf8mb4_[a-zA-Z0-9_]+',collation),'Unexpected collation')
    grants=''.join(f'GRANT {rights} ON login.{table} TO {ACCOUNT};' for table,rights in APP_PRIVS.items())
    NEW.sql(f"""SET SESSION sql_log_bin=0;
        CREATE DATABASE login CHARACTER SET utf8mb4 COLLATE {collation};
        CREATE USER {ACCOUNT} IDENTIFIED BY '{app}';
        CREATE USER {FEED} IDENTIFIED BY '{stream}' REQUIRE SSL WITH MAX_USER_CONNECTIONS 2;
        GRANT REPLICATION SLAVE ON *.* TO {FEED};""")
    atomic(WORK/'grants.sql','SET SESSION sql_log_bin=0; '+grants)
    certificate()
    system('stop',SERVICE)
    atomic(CONF,new_config(True),0o644)
    DROP.parent.mkdir(mode=0o755,exist_ok=True)
    atomic(DROP,f"""[Unit]
Description=ApplyWeek dedicated Production primary
After=tailscaled.service
Wants=tailscaled.service
StartLimitIntervalSec=0
[Service]
RuntimeDirectoryMode=0711
IPAddressAllow=
IPAddressAllow={PEER}/32
Restart=on-failure
RestartSec=8
""",0o644)
    system('daemon-reload')
    system('start',SERVICE)
    verify_primary()
    atomic(PUBLIC_CA,(STORE/'replica-ca.pem').read_bytes(),0o644)
    atomic(WORK/'staged','ready\n')
    say('PASS dedicated primary ready for a private TLS check. Original Production is still live.')


def original_writer():
    # Derive the old service login from the actual TCP session. No personal user is altered.
    code = """
    mysqli_report(MYSQLI_REPORT_ERROR|MYSQLI_REPORT_STRICT);
    $c = parse_ini_file($argv[1],false,INI_SCANNER_RAW);
    if ($c['database'] !== 'login' || isset($c['socket'])) exit(2);
    $db = new mysqli('127.0.0.1',$c['user'],$c['password'],'login');
    echo $db->query('SELECT CURRENT_USER()')->fetch_row()[0];
    """
    name=execute(['/usr/bin/php','-d','display_errors=0','-d','log_errors=0','-r',code,str(APP)],
                 step='Identify existing writer',**identity(USER)).decode()
    require(re.fullmatch(r'[a-zA-Z0-9_]+@(?:localhost|127\.0\.0\.1)',name),'Unexpected writer')
    user,host=name.split('@')
    require(user.lower() not in ['root','mysql','aw_prod_stream'],'Unexpected service identity')
    account=f"'{user}'@'{host}'"
    grants=OLD.sql('SHOW GRANTS FOR '+account).splitlines()
    require(len(grants)>=2 and all(line.startswith('GRANT USAGE ON *.* TO ') or
            (' ON '+chr(96)+'login'+chr(96)+'.' in line and 'GRANT OPTION' not in line) for line in grants),
            'Shared permissions detected. Leave original writer alone')
    require(OLD.sql(f"SELECT COUNT(*) FROM mysql.user WHERE user='{user}' AND account_locked='N'")=='1',
            'Unexpected alternate writer')
    require(OLD.sql("SELECT COUNT(*) FROM mysql.user WHERE user='aw_prod_stream' AND "
                    "host='127.0.0.1' AND account_locked='N'")=='1','Unexpected local feed')
    return account


def lock_old(locked):
    account=(WORK/'writer').read_text().strip()
    require(re.fullmatch(r"'[a-zA-Z0-9_]+'@'(?:localhost|127\.0\.0\.1)'",account),'Check saved service account')
    verb='LOCK' if locked else 'UNLOCK'
    OLD.sql(f"SET SESSION sql_log_bin=0; ALTER USER {account}, {OLD_FEED} ACCOUNT {verb}")
    if locked:
        user=account.split("'")[1]
        require(OLD.sql("SELECT COUNT(*) FROM information_schema.processlist WHERE id<>CONNECTION_ID() "
                        f"AND (db='login' OR user IN ('{user}','aw_prod_stream'))")=='0',
                'Production still has active connections')


def prepare(key):
    require(re.fullmatch('[0-9a-f]{64}',key),'Check the receiver public key')
    if (WORK/'staged').exists():
        verify_primary()
        require(not READY.exists() and (WORK/'public.hex').read_text().strip()==key,
                'Already moved or key changed')
        say('PASS dedicated primary already staged.')
        return
    original_writer()
    backup_before_changes(key)
    try:
        configure_primary()
    except BaseException:
        reset_original()
        raise


def delivery():
    # The source dump and starting position are taken together while the writer is paused.
    seed=NEW.export(seed=True)
    file,pos=coordinates(seed)
    require(re.fullmatch(r'prod-bin\.[0-9]{6,}',file) and pos>=4,'Unexpected starting position')
    tables=sorted(re.findall(rb'(?m)^CREATE TABLE \x60([a-z_]+)\x60',seed))
    require(tables==[t.encode() for t in TABLES],'Production schema differs')
    rows=NEW.rows()
    require(OLD.rows()==rows,'Source changed during move')
    collation=NEW.sql("SELECT DEFAULT_COLLATION_NAME FROM information_schema.schemata WHERE schema_name='login'")
    payload=dict(version=1,schema='login',server_id=49002,uuid=NEW.sql('SELECT @@server_uuid'),
                 file=file,pos=pos,collation=collation,password=(WORK/'stream').read_text(),
                 ca=(STORE/'replica-ca.pem').read_text(),dump=base64.b64encode(seed).decode(),
                 rows_sha256=hashlib.sha256(b'\n'.join(rows)).hexdigest())
    seal='$b=stream_get_contents(STDIN);echo sodium_crypto_box_seal($b,hex2bin($argv[1]));'
    key=(WORK/'public.hex').read_text().strip()
    data=json.dumps(payload).encode()
    sealed=execute(['/usr/bin/php','-r',seal,key],data,step='Encrypt delivery')
    require(len(sealed)==len(data)+48 and len(sealed)<=64*1024**2,'Check delivery size')
    digest=hashlib.sha256(sealed).hexdigest()
    atomic(WORK/'sealed.sha256',digest+'\n')
    atomic(WORK/'start',f'{file} {pos}\n')
    atomic(REQUEST,sealed,owner=USER)
    say(f'PASS {len(rows)} rows compared across all five tables. Start {file} {pos}.')
    say('SHA256 '+digest)


def status():
    require(READY.is_file(),'Primary has not been activated')
    verify_primary()
    config_test()
    system('is-active',WORKER)
    require(NEW.sql('SHOW TABLES IN login').split()==TABLES,'Check Production schema')
    peers=NEW.sql("SELECT COUNT(*) FROM information_schema.processlist WHERE "
                  "user='aw_s3_stream' AND command LIKE 'Binlog Dump%'")
    say('PASS Production worker, dedicated socket and five tables. Active streams '+peers+'.')
    file,pos=NEW.sql('SHOW BINARY LOG STATUS').split()[:2]
    require(re.fullmatch(r'prod-bin\.[0-9]{6,}',file) and pos.isdigit(),'Check primary log')
    say(file+' '+pos)


def interrupted(*_):
    raise RuntimeError('Maintenance interrupted')


def worker_unit(original):
    # A systemd drop-in cannot clear an existing Requires dependency.
    require(original.count('mysql.service')==2 and
            '\nAfter=network-online.target mysql.service\nRequires=mysql.service\n' in original,
            'Unexpected worker dependencies')
    return original.replace('After=network-online.target mysql.service\nRequires=mysql.service',
        'After=network-online.target '+SERVICE+'\nWants='+SERVICE).replace(
        '[Service]\n','[Service]\nExecStartPre=/usr/bin/test -S /run/applyweek-hsb/mysql.sock\n')


def cutover():
    require((WORK/'staged').is_file() and not READY.exists() and not os.path.lexists(REQUEST),
            'Require an unactivated primary and a fresh packet path')
    require(APP.read_bytes()==(WORK/'original.ini').read_bytes(),'Live database settings have changed')
    verify_primary()
    require(not NEW.sql('SHOW TABLES FROM login'),'Target must be empty')
    require(not WORKER_UNIT.is_symlink() and WORKER_UNIT.read_bytes()==(ROOT/'systemd'/WORKER).read_bytes(),
            'Review the Production service file')
    candidate=worker_unit(WORKER_UNIT.read_text())
    atomic(WORK/'worker.service',WORKER_UNIT.read_bytes())
    for unit in ['mysql.service',WORKER,SERVICE]:
        system('is-active',unit)
    writer=original_writer()
    require(OLD.sql('SHOW TABLES IN login').split()==TABLES,'Unexpected table list')
    execute(['/usr/bin/php','-r',"exit(function_exists('sodium_crypto_box_seal')?0:1);"],step='Check encryption')
    start=time.monotonic()
    say('Starting bounded Production worker pause.')
    signal.signal(signal.SIGALRM,interrupted)
    signal.alarm(300)
    try:
        system('stop',WORKER)
        atomic(WORK/'writer',writer)
        lock_old(True)
        snapshot=dump_original()
        atomic(WORK/'final.sql',snapshot)
        execute(NEW.command('mysql')+['--binary-mode','login'],
                b'SET SESSION sql_log_bin=0;\n'+snapshot,step='Load dedicated primary')
        NEW.sql((WORK/'grants.sql').read_text())
        atomic(APP,(WORK/'candidate.ini').read_bytes(),owner=USER)
        config_test()
        delivery()
        atomic(WORKER_UNIT,candidate,0o644)
        atomic(ETC/'primary.py',Path(__file__).read_bytes())
        system('daemon-reload')
        require(SERVICE in system('show',WORKER,'-p','After','--value').split() and
                'mysql.service' not in system('show',WORKER,'-p','Requires','--value').split(),
                'Check the Production worker dependency')
        # Once activated, the old database must never receive newer Production writes.
        atomic(READY,'49002\n',0o644)
    except BaseException:
        signal.alarm(0)
        for sig in (signal.SIGHUP,signal.SIGTERM,signal.SIGINT):
            signal.signal(sig,signal.SIG_IGN)
        if not READY.exists():
            if (WORK/'sealed.sha256').exists() and REQUEST.is_file():
                REQUEST.unlink()
            reset_original()
        else:
            system('start',WORKER)
        raise
    signal.alarm(0)
    system('start',WORKER)
    say(f'PASS worker started after {time.monotonic()-start:.1f} seconds. Verify the website.')
    time.sleep(2)
    status()


def main(args):
    require(os.geteuid()==0 and socket.gethostname()=='it490server2','Run with sudo on Server 2')
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    if args==['status']:
        status()
        return
    require(os.environ.get('SUDO_USER')==USER,'Use sudo as the frontend operator on Server 2')
    for sig in (signal.SIGHUP,signal.SIGTERM,signal.SIGINT):
        signal.signal(sig,interrupted)
    WORK.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    with open('/run/lock/applyweek-worker.lock','a') as deploy, (WORK.parent/'migration.lock').open('a') as db:
        for lock in (deploy,db):
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if len(args)==2 and args[0]=='prepare':
            prepare(args[1])
        elif args==['cutover']:
            cutover()
        else:
            raise RuntimeError('Use prepare PUBLIC_KEY, cutover or status')


if __name__=='__main__':
    try:
        main(sys.argv[1:])
    except RuntimeError as error:
        sys.exit('STOP '+str(error))
    except Exception as error:
        sys.exit('STOP '+type(error).__name__+' near line '+str(error.__traceback__.tb_lineno)+'. Inspect service state.')
