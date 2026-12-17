"""Install the second RPC path on Server 2. Never authorize a writer or change live routing."""
import json
import os
from pathlib import Path
import pwd
import re
import socket
import stat
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
DEST = Path('/opt/applyweek-quorum-worker')
PRIVATE = Path('/etc/applyweek-quorum-worker')
UNITS = Path('/etc/systemd/system')
OBSERVE = 'applyweek-quorum-observe.service'
ACTIVE = 'applyweek-quorum-worker.service'
FILES = ('get_host_info.inc','path.inc','rabbitMQLib.inc','login.php.inc','planner.php.inc',
         'testRabbitMQServer.php','logging/events.php')
ADDRESSES = ('100.86.240.7','100.95.194.75','100.86.153.21')


def require(check, message):
    if not check:
        raise RuntimeError(message)


def system(*args):
    return subprocess.check_output(('systemctl', *args), timeout=45, text=True).strip()


def unit(observe):
    # No Install section for the serving worker. A human must arrange the role first.
    if observe:
        route = 'Conflicts='+ACTIVE
        mode = '--observe'
        install = '[Install]\nWantedBy=multi-user.target\n'
    else:
        route = ('ConditionPathExists=/run/applyweek-ha/permit.json\n'
                 'ConditionPathExists=/etc/applyweek-quorum-worker/authorized\nConflicts='+OBSERVE)
        mode = '--active'
        install = ''
    return f"""[Unit]
Description=ApplyWeek private message worker {mode}
After=network-online.target applyweek-hsb.service
Wants=network-online.target
{route}

[Service]
Type=exec
WorkingDirectory={DEST}
DynamicUser=yes
UMask=0077
LoadCredential=worker.json:{PRIVATE}/worker.json
LoadCredential=database.ini:/home/aiden_shal/git/applyweek-integration/config/private/database.ini
ExecStart=/usr/bin/php -d display_errors=0 -d log_errors=0 {DEST}/live_worker.php {mode}
Restart=on-failure
RestartSec=10
MemoryHigh=64M
MemoryMax=96M
MemorySwapMax=0
LimitCORE=0
NoNewPrivileges=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectHome=yes
ProtectSystem=strict
RestrictAddressFamilies=AF_UNIX AF_INET
IPAddressDeny=any
IPAddressAllow={' '.join(x+'/32' for x in ADDRESSES)}
{install}"""


def private_file(path):
    with os.fdopen(os.open(path, os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'rb') as f:
        info = os.fstat(f.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_nlink==1 and not info.st_mode & 0o077
                and info.st_uid in (0, pwd.getpwnam('aiden_shal').pw_uid)
                and 0 < info.st_size < 1024, 'Expected a protected local worker file')
        data = f.read()
    value = json.loads(data)
    require(set(value)=={'user','worker_key','password'} and value['user']=='aw_worker'
            and re.fullmatch('[a-f0-9]{128}',value['worker_key'])
            and re.fullmatch('[a-f0-9]{64}',value['password']), 'Check the worker role')
    return data


def directory(path,mode):
    if not os.path.lexists(path):
        path.mkdir()
        path.chmod(mode)
    info = path.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid==0 and stat.S_IMODE(info.st_mode)==mode,
            'Review directory '+str(path))


def put(path, data, mode=0o644):
    if not os.path.lexists(path):
        with path.open('xb') as f:
            f.write(data)
            os.fchmod(f.fileno(),mode)
    info=path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_uid==0 and info.st_nlink==1
            and stat.S_IMODE(info.st_mode)==mode and path.read_bytes()==data,
            'Existing file differs, keep for review '+str(path))


def install(key):
    require(system('is-active','applyweek-backend')=='active','Check the current backend')
    app=Path(system('show','applyweek-backend','-p','WorkingDirectory','--value'))
    require(app.parent==Path('/opt/applyweek/workers') and app.name.startswith('prod.'),
            'Expected the existing Production backend')
    require(not (PRIVATE/'authorized').exists() and not Path('/run/applyweek-ha/permit.json').exists(),
            'Do not install over an authorized worker')
    files={p:(ROOT/p).read_bytes() for p in FILES}
    require(all((app/p).read_bytes()==data for p,data in files.items()),
            'Production does not match the reviewed PHP dispatcher')
    files['live_worker.php']=(HERE/'live_worker.php').read_bytes()
    secret=private_file(key)
    for host in ADDRESSES:
        with socket.create_connection((host,5678),timeout=4):
            pass
    directory(PRIVATE,0o700)
    directory(DEST,0o755)
    directory(DEST/'logging',0o755)
    put(PRIVATE/'worker.json',secret,0o600)
    for name,data in files.items():
        put(DEST/name,data)
        subprocess.run(['/usr/bin/php','-l',DEST/name],check=True,stdout=subprocess.DEVNULL)
    for name in (ACTIVE,OBSERVE):
        put(UNITS/name,unit(name==OBSERVE).encode())
    system('daemon-reload')
    system('enable','--now',OBSERVE)
    time.sleep(5)
    require(system('is-active',OBSERVE)=='active' and system('is-active','applyweek-backend')=='active',
            'Check both worker services')
    print('PASS original worker and read-only queue observer running. Run the independent client probe.')


if __name__ == '__main__':
    try:
        os.umask(0o077)
        require(socket.gethostname()=='it490server2' and os.geteuid()==0 and
                os.environ.get('SUDO_USER')=='aiden_shal' and len(sys.argv)==2,
                'Run with sudo on Server 2 and pass the private worker file')
        install(Path(sys.argv[1]))
    except RuntimeError as error:
        sys.exit('STOP '+str(error))
    except Exception as error:
        sys.exit('STOP '+type(error).__name__+' during staging. Check the observer unit and broker connectivity.')
