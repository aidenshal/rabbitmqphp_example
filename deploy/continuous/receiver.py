"""Server 3 only. Set up a separate encrypted, read-only Production MySQL receiver."""
import base64
import fcntl
from getpass import getpass
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import resource
import secrets
import shutil
import socket
import stat
import subprocess
import sys
import time

NAME = 'applyweek-receiver'
ROOT = Path('/var/lib') / NAME
VAULT = ROOT / 'vault'
IMAGE = ROOT / 'mysql.luks'
DEVICE = Path('/dev/mapper') / NAME
STORE = VAULT / 'mysql'
ETC = Path('/etc') / NAME
BIN = Path('/opt') / NAME
CACHE = Path('/home/aidens/.cache/applyweek-mysql84/root/usr')
UNITS = Path('/etc/systemd/system')
SERVICE, PROBE, TIMER = NAME+'.service', NAME+'-check.service', NAME+'-check.timer'
TABLES = ['applyweek_actions', 'applyweek_jobs', 'applyweek_preferences', 'sessions', 'users']
SOURCE, PORT = '100.103.127.97', 3312
SOCKET = '/run/applyweek-receiver/db.sock'
ENV = dict(PATH='/usr/sbin:/usr/bin:/sbin:/bin', LC_ALL='C.UTF-8', MYSQL_HISTFILE='/dev/null',
           MYSQL_TEST_LOGIN_FILE='/nonexistent')
LIBS = str(BIN/'lib/x86_64-linux-gnu')
FILE = r'prod-bin\.[0-9]{6,}'
LIMIT = 64 * 1024**2


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def command(*args, data=b'', user=None, timeout=120, step='service operation'):
    # Never put SQL, passphrases, or credentials in process arguments or the journal.
    options = {}
    env = ENV.copy()
    if user:
        account = pwd.getpwnam(user)
        options.update(user=account.pw_uid, group=account.pw_gid, extra_groups=[])
        if user == NAME:
            env.update(LD_LIBRARY_PATH=LIBS)
    p = subprocess.run(args, input=data, capture_output=True, cwd='/', env=env, timeout=timeout, **options)
    error = re.search(rb'ERROR ([0-9]+)', p.stderr)
    require(p.returncode == 0, step+' failed'+(' (MySQL '+error[1].decode()+')' if error else ''))
    return p.stdout


def systemctl(*args):
    command('systemctl', *args, step='systemctl '+' '.join(args))


def new(path, contents, mode=0o600, db=False):
    with path.open('xb') as out:
        out.write(contents if isinstance(contents, bytes) else contents.encode())
        if db:
            os.fchown(out.fileno(), pwd.getpwnam(NAME).pw_uid, -1)
        os.fchmod(out.fileno(), mode)


def mysql(query, *, initial=False, binary=False, headings=False):
    defaults = '--no-defaults' if initial else '--defaults-file='+str(STORE/'admin.cnf')
    args = [BIN/'bin/mysql', defaults, '--protocol=socket', '--socket='+SOCKET, '--user=root',
            '--default-character-set=utf8mb4', '--connect-timeout=3', '--batch', '--raw']
    if not headings:
        args.append('--skip-column-names')
    if binary:
        args += ['--binary-mode', 'login']
    payload = query if isinstance(query, bytes) else (query+'\n').encode()
    return command(*args, data=payload, user=NAME, step='Private MySQL query').decode().strip()


def row_hash():
    # Match ha/production_copy.py Database.rows() exactly, without displaying the dump.
    dump = command(BIN/'bin/mysqldump', '--defaults-file='+str(STORE/'admin.cnf'), '--user=root',
                   '--protocol=socket', '--socket='+SOCKET, '--default-character-set=utf8mb4',
                   '--single-transaction', '--quick', '--set-gtid-purged=OFF', '--no-tablespaces',
                   '--hex-blob', '--order-by-primary', '--skip-extended-insert', '--skip-comments',
                   '--skip-dump-date', '--skip-triggers', '--skip-add-drop-table', '--no-create-info',
                   'login', *TABLES, user=NAME, step='Local snapshot comparison')
    values = [line for line in dump.splitlines() if line.startswith(b'INSERT INTO ')]
    return hashlib.sha256(b'\n'.join(values)).hexdigest()


def open_volume(create=False):
    require(sys.stdin.isatty(), 'Enter the vault passphrase in the private terminal.')
    require(not os.path.lexists(DEVICE) and not VAULT.is_mount(), 'Existing mapping. Inspect before proceeding.')
    if create:
        print('Create a NEW receiver passphrase, at least 16 characters. Save it for every Server 3 reboot.', flush=True)
        while True:
            key = getpass('New receiver passphrase: ')
            if len(key) >= 16 and key == getpass('Confirm receiver passphrase: '):
                break
            print('Too short or mismatched. Try again.')
        # Never format an existing path, device, or the earlier snapshot.
        with IMAGE.open('xb') as f:
            os.posix_fallocate(f.fileno(), 0, 2*1024**3)
        command('cryptsetup', 'luksFormat', '--type', 'luks2', '--pbkdf', 'argon2id',
                '--pbkdf-memory', '131072', '--pbkdf-parallel', '1', '--key-file', '-', IMAGE,
                data=key.encode(), step='Create new LUKS2 image')
    else:
        require(IMAGE.is_file() and not IMAGE.is_symlink(), 'Missing receiver image.')
        key = getpass('Unlock receiver passphrase: ')
    command('cryptsetup', 'open', '--type', 'luks2', '--key-file', '-', IMAGE, NAME,
            data=key.encode(), step='Unlock receiver')
    try:
        if create:
            command('mkfs.ext4', '-q', '-m', '0', DEVICE, step='Initialize fresh receiver filesystem')
        command('mount', '-o', 'nodev,nosuid,noexec', DEVICE, VAULT, step='Mount encrypted receiver')
    except BaseException:
        command('cryptsetup', 'close', NAME, step='Close new mapping')
        raise


def mounted():
    require(VAULT.is_mount() and DEVICE.is_block_device() and DEVICE.stat().st_rdev == VAULT.stat().st_dev,
            'Receiver locked. Use unlock.')


def install_runtime():
    # Copy only the verified private runtime. Neither the cache binaries nor the MySQL client run as root.
    uid = pwd.getpwnam(NAME).pw_uid
    BIN.mkdir(mode=0o700)
    os.chown(BIN, uid, -1)
    command('tar', '-xf', '-', '-C', BIN, '--no-same-owner', '--no-same-permissions',
            data=command('tar', '-cf', '-', '-C', CACHE, 'bin', 'lib', 'sbin', 'share',
                         user='aidens', step='Read verified cache'),
            user=NAME, step='Stage private runtime')
    for exe in ['sbin/mysqld','bin/mysql','bin/mysqldump']:
        version = command(BIN/exe, '--no-defaults', '--version', user=NAME, step='Check '+exe)
        require(re.search(rb'\b8\.4\.\d+',version), 'Expected a MySQL 8.4 private runtime.')


def install_units():
    new(ETC/'receiver.cnf', f"""[mysqld]
basedir={BIN}
lc-messages-dir={BIN}/share/mysql-8.4
plugin-dir={BIN}/lib/mysql/plugin
datadir={STORE}/data
tmpdir={STORE}/tmp
socket={SOCKET}
pid-file=/run/{NAME}/mysql.pid
log-error={STORE}/mysql.log
server-id=49003
skip-networking
mysqlx=OFF
secure-file-priv=NULL
local-infile=OFF
event-scheduler=OFF
super-read-only=ON
skip-log-bin
replicate-do-db=login
replicate-wild-do-table=login.%
relay-log=receiver-relay
relay-log-recovery=ON
relay-log-space-limit=128M
max-relay-log-size=8M
replica-parallel-workers=1
innodb-buffer-pool-size=64M
innodb-redo-log-capacity=32M
innodb-log-buffer-size=8M
max-connections=12
table-open-cache=64
""", 0o644)
    new(ETC/'receiver.py', Path(__file__).read_bytes())
    new(UNITS/SERVICE, f"""[Unit]
Description=ApplyWeek Production MySQL receiver on Server 3
ConditionPathIsMountPoint={VAULT}
After=network-online.target tailscaled.service
RequiresMountsFor={VAULT}
[Service]
Type=exec
User={NAME}
Group={NAME}
RuntimeDirectory={NAME}
RuntimeDirectoryMode=0700
Environment=LD_LIBRARY_PATH={LIBS}
ExecStart={BIN}/sbin/mysqld --defaults-file={ETC}/receiver.cnf
UMask=0077
ProtectHome=yes
ProtectSystem=strict
PrivateTmp=yes
NoNewPrivileges=yes
RestrictAddressFamilies=AF_UNIX AF_INET
IPAddressDeny=any
IPAddressAllow={SOURCE}/32
ReadWritePaths={STORE}
MemoryHigh=420M
MemoryMax=600M
MemorySwapMax=0
LimitCORE=0
Restart=on-failure
RestartSec=10
TimeoutStopSec=90
[Install]
WantedBy=multi-user.target
""", 0o644)
    new(UNITS/PROBE, f"""[Unit]
Description=Check ApplyWeek Production receiver progress
ConditionPathIsMountPoint={VAULT}
ConditionPathExists={ROOT}/initialized
After={SERVICE}
[Service]
Type=oneshot
ExecStart=/usr/bin/python3 -IB {ETC}/receiver.py status
ProtectSystem=strict
ProtectHome=yes
PrivateNetwork=yes
NoNewPrivileges=yes
LimitCORE=0
""", 0o644)
    new(UNITS/TIMER, f"""[Unit]
Description=Watch ApplyWeek Production receiver
ConditionPathIsMountPoint={VAULT}
[Timer]
OnActiveSec=30s
OnUnitInactiveSec=60s
AccuracySec=5s
[Install]
WantedBy=timers.target
""", 0o644)
    command('systemd-analyze','verify', UNITS/SERVICE, UNITS/PROBE, UNITS/TIMER, step='Unit validation')
    systemctl('daemon-reload')


def start(initial=False):
    mounted()
    systemctl('start',SERVICE)
    for i in range(160):
        try:
            if Path(SOCKET).is_socket() and mysql('SELECT 1', initial=initial) == '1':
                return
        except RuntimeError:
            pass
        time.sleep(.25)
    raise RuntimeError('Receiver socket not ready. Check private service state.')


def prepare():
    for path in [ROOT, BIN, ETC, DEVICE, UNITS/SERVICE, UNITS/TIMER, UNITS/PROBE]:
        require(not os.path.lexists(path), 'Existing path, no replacement: '+str(path))
    require(shutil.disk_usage('/var/lib').free > 4*1024**3, 'Need 4 GiB available.')
    require(int(Path('/proc/meminfo').read_text().split('MemAvailable:')[1].split()[0]) > 1100*1024,
            'Insufficient free memory for installation.')
    require((CACHE/'sbin/mysqld').is_file(), 'Stage MySQL 8.4 first.')
    require(sys.stdin.isatty(), 'Open an interactive terminal.')
    command('useradd','--system','--user-group','--no-create-home','--home-dir',ROOT,
            '--shell','/usr/sbin/nologin',NAME, step='Create dedicated service account')
    ROOT.mkdir()
    ROOT.chmod(0o711)
    ETC.mkdir()
    ETC.chmod(0o755)
    VAULT.mkdir()
    install_runtime()
    install_units()
    open_volume(True)
    VAULT.chmod(0o711)
    for folder in [STORE, STORE/'data', STORE/'tmp']:
        folder.mkdir(mode=0o700)
        os.chown(folder, pwd.getpwnam(NAME).pw_uid, -1)
    command(BIN/'sbin/mysqld','--defaults-file='+str(ETC/'receiver.cnf'),'--initialize-insecure',
            '--super-read-only=OFF',user=NAME,step='Initialize empty MySQL')
    start(True)
    require(mysql('SELECT @@server_id,@@skip_networking,@@datadir',initial=True).split() ==
            ['49003','1',str(STORE/'data')+'/'], 'Unexpected receiver socket.')
    password=secrets.token_hex(24)
    new(STORE/'admin.cnf','[client]\npassword='+password+'\n',db=True)
    mysql("SET GLOBAL super_read_only=OFF; SET GLOBAL read_only=OFF; "
          f"ALTER USER 'root'@'localhost' IDENTIFIED BY '{password}'; SET GLOBAL super_read_only=ON;",initial=True)
    require(mysql('SELECT @@super_read_only')=='1','Check read-only state.')
    pair = command('/usr/bin/php','-r','echo sodium_crypto_box_keypair();',step='Generate delivery key')
    require(len(pair)==64,'Invalid delivery key.')
    new(VAULT/'delivery.key', pair)
    public=command('/usr/bin/php','-r','echo sodium_crypto_box_publickey(stream_get_contents(STDIN));',
                   data=pair,step='Read public key')
    require(len(public)==32,'Invalid public key.')
    new(ROOT/'public.hex',public.hex()+'\n',0o644)
    print('PASS Server 3 encrypted receiver ready. Waiting for one authenticated Production delivery.')


def packet(path, digest):
    require(path.is_absolute() and re.fullmatch('[0-9a-f]{64}',digest), 'Invalid packet arguments.')
    f = path.lstat()
    require(stat.S_ISREG(f.st_mode) and f.st_uid==pwd.getpwnam('aidens').pw_uid and f.st_mode&0o077==0
            and 48<f.st_size<=LIMIT, 'Require a private, operator-owned packet.')
    sealed = command('head','-c',str(LIMIT+1),'--',path,user='aidens',step='Read packet')
    require(len(sealed)==f.st_size and hashlib.sha256(sealed).hexdigest()==digest,'Packet digest mismatch.')
    code = '$b=stream_get_contents(STDIN); $p=sodium_crypto_box_seal_open(substr($b,64),substr($b,0,64)); if($p===false)exit(1);echo $p;'
    raw = command('/usr/bin/php','-d','display_errors=0','-r',code,
                  data=(VAULT/'delivery.key').read_bytes()+sealed,step='Open authenticated delivery')
    return validate(json.loads(raw))


def validate(d):
    require(d['version']==1 and d['schema']=='login' and d['server_id']==49002 and
            re.fullmatch(r'[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}',d['uuid']) and
            re.fullmatch(FILE,d['file']) and type(d['pos']) is int and d['pos']>=4 and
            re.fullmatch(r'utf8mb4_[a-zA-Z0-9_]+',d['collation']) and
            re.fullmatch('[a-f0-9]{30}',d['password']) and re.fullmatch('[a-f0-9]{64}',d['rows_sha256']),
            'Unexpected Production source or coordinates.')
    require(d['ca'].startswith('-----BEGIN CERTIFICATE-----') and 'PRIVATE KEY' not in d['ca'],
            'Invalid public CA.')
    dump=base64.b64decode(d['dump'],validate=True)
    coords=re.findall(rb"(?m)^-- CHANGE REPLICATION SOURCE TO SOURCE_LOG_FILE='([a-zA-Z0-9_.-]+)', SOURCE_LOG_POS=([0-9]+);", dump)
    require(coords==[(d['file'].encode(),str(d['pos']).encode())], 'Dump coordinates disagree.')
    require(sorted(re.findall(rb'(?m)^CREATE TABLE `([a-z_]+)`',dump)) == [s.encode() for s in TABLES],
            'Check the five expected table names.')
    return d,dump


def state():
    raw = mysql('SHOW REPLICA STATUS\\G', headings=True)
    return dict(line.strip().split(': ',1) for line in raw.splitlines() if ': ' in line.strip())


def status(file=None,pos=None,attempts=1):
    mounted()
    require(mysql('SELECT @@server_id,@@read_only,@@super_read_only,@@skip_networking').split() ==
            ['49003','1','1','1'], 'Check read-only receiver and socket restriction.')
    require(mysql("SELECT schema_name FROM information_schema.schemata WHERE schema_name NOT IN ('mysql','sys','information_schema','performance_schema')")=='login'
            and mysql('SHOW TABLES FROM login').split()==TABLES, 'Unexpected database or table.')
    require(mysql('SELECT COUNT(*) FROM performance_schema.replication_connection_configuration')=='1',
            'Expected one replication connection.')
    uuid=(VAULT/'source.uuid').read_text().strip()
    for attempt in range(attempts):
        info=state()
        if info.get('Replica_IO_Running')=='Yes' and info.get('Replica_SQL_Running')=='Yes':
            break
        if attempt+1<attempts:
            time.sleep(1)
    expected={'Source_UUID':uuid,'Source_Server_Id':'49002','Source_Host':SOURCE,'Source_Port':str(PORT),
              'Source_User':'aw_s3_stream','Source_SSL_Allowed':'Yes','Source_SSL_Verify_Server_Cert':'Yes',
              'Replicate_Do_DB':'login','Replicate_Wild_Do_Table':'login.%','Replica_IO_Running':'Yes',
              'Replica_SQL_Running':'Yes','Last_IO_Errno':'0','Last_SQL_Errno':'0'}
    for name,value in expected.items():
        require(info.get(name)==value, 'Check '+name+' (I/O '+info.get('Last_IO_Errno','?')+
                ', SQL '+info.get('Last_SQL_Errno','?')+').')
    file = file or info['Source_Log_File']
    pos = info['Read_Source_Log_Pos'] if pos is None else pos
    require(re.fullmatch(FILE,file) and str(pos).isdigit() and int(pos)>=4,'Invalid source checkpoint.')
    wait=mysql(f"SELECT SOURCE_POS_WAIT('{file}',{int(pos)},15)")
    require(wait.isdigit(),'Receiver has not reached the requested checkpoint.')
    info=state()
    require(info['Seconds_Behind_Source'].isdigit(), 'Lag unavailable.')
    print(json.dumps(dict(ok=True,read_only=True,tls=True,schema='login',server_id=49003,source_id=49002,
                          file=info['Relay_Source_Log_File'],pos=int(info['Exec_Source_Log_Pos']),
                          lag=int(info['Seconds_Behind_Source']))))


def activate():
    status(attempts=25)
    if not (ROOT/'initialized').exists():
        new(ROOT/'initialized','login\n')
    systemctl('enable', SERVICE,TIMER)
    systemctl('start', PROBE,TIMER)


def receive(path,digest):
    mounted()
    require(not (ROOT/'initialized').exists(),'Already initialized. No changes made.')
    d,dump=packet(path,digest)
    require(mysql('SELECT @@server_id,@@skip_networking,@@super_read_only').split()==['49003','1','1']
            and mysql('SELECT @@server_uuid')!=d['uuid'],'Unexpected local identity.')
    if state():
        require((VAULT/'source.uuid').read_text().strip()==d['uuid'],'Different source already configured.')
        activate()
        return
    if not mysql("SHOW DATABASES LIKE 'login'"):
        try:
            mysql('SET GLOBAL super_read_only=OFF; SET GLOBAL read_only=OFF; '
                  'CREATE DATABASE login CHARACTER SET utf8mb4 COLLATE '+d['collation'])
            mysql(dump,binary=True)
        finally:
            mysql('SET GLOBAL super_read_only=ON')
    require(row_hash()==d['rows_sha256'],'All five tables must match the Production snapshot before streaming.')
    print('PASS all five Production tables match the starting snapshot.',flush=True)
    for file,content in [(STORE/'ca.pem',d['ca']),(VAULT/'source.uuid',d['uuid'])]:
        if not file.exists():
            new(file,content,0o644)
        require(file.read_text()==content,'Existing source metadata differs.')
    mysql(f"""CHANGE REPLICATION SOURCE TO SOURCE_HOST='{SOURCE}', SOURCE_PORT={PORT},
           SOURCE_USER='aw_s3_stream', SOURCE_PASSWORD='{d['password']}', SOURCE_SSL=1,
           SOURCE_SSL_CA='{STORE}/ca.pem', SOURCE_SSL_VERIFY_SERVER_CERT=1,
           SOURCE_LOG_FILE='{d['file']}', SOURCE_LOG_POS={d['pos']}, SOURCE_AUTO_POSITION=0,
           SOURCE_CONNECT_RETRY=5, SOURCE_RETRY_COUNT=86400, SOURCE_HEARTBEAT_PERIOD=2;
           START REPLICA;""")
    activate()


def main(args):
    require(os.geteuid()==0 and socket.gethostname()=='it490server3','Run with sudo on Server 3.')
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    if len(args) in [1,3] and args[0]=='status':
        status(*args[1:])
        return
    require(os.environ.get('SUDO_USER')=='aidens','Use sudo as aidens on Server 3.')
    with open('/run/applyweek-receiver.lock','a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if args==['prepare']:
            prepare()
        elif args==['unlock']:
            if not VAULT.is_mount():
                open_volume()
            start()
            if (VAULT/'source.uuid').exists():
                activate()
            else:
                print('PASS unlocked, waiting for import.')
        elif len(args)==3 and args[0]=='import':
            receive(Path(args[1]),args[2])
        else:
            raise RuntimeError('Use prepare, unlock, import PATH SHA256, or status [FILE POSITION].')


if __name__=='__main__':
    try:
        main(sys.argv[1:])
    except RuntimeError as e:
        sys.exit('STOP '+str(e))
    except Exception as e:
        sys.exit('STOP '+type(e).__name__+' during receiver setup. Preserve the encrypted volume.')
