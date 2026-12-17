"""Connect only the unadvertised Server 4 site to the checked Production client."""
import os
from pathlib import Path
import pwd
import socket
import stat
import subprocess
import sys
import tempfile

HERE=Path(__file__).resolve().parent
SITE=Path('/srv/applyweek-standby/web/1.0.12')
ETC=Path('/etc/applyweek-standby/web')
CLIENT=Path('/etc/applyweek-ha/client')
UNIT=Path('/etc/systemd/system')
NAME='applyweek-standby-planner'
LINK=SITE/'rabbitMQLib.inc'
ORIGINAL=ETC/LINK.name
TARGET=CLIENT/LINK.name
ENV={'PATH':'/usr/sbin:/usr/bin:/sbin:/bin','LC_ALL':'C'}


def check(condition,reason):
    if not condition:
        raise RuntimeError(reason)


def run(*args,as_web=False):
    options={}
    if as_web:
        user=pwd.getpwnam('applyweek-web4')
        options=dict(user=user.pw_uid,group=user.pw_gid,extra_groups=[])
    p=subprocess.run(args,env=ENV,cwd='/',capture_output=True,timeout=48,**options)
    check(p.returncode==0,'Check '+str(args[0])+' and the private planner unit')
    return p.stdout.decode().strip()


def verify(path,folder=False):
    info=path.lstat()
    check(info.st_uid==0 and not info.st_mode & 0o022 and
          (stat.S_ISDIR(info.st_mode) if folder else stat.S_ISREG(info.st_mode)),
          'Review protected path '+str(path))


def relink(destination):
    # Replace one symlink in a protected directory. Both original files are retained.
    with tempfile.TemporaryDirectory(dir=SITE) as temp:
        new=Path(temp)/LINK.name
        new.symlink_to(destination)
        os.replace(new,LINK)


def preflight():
    check(os.geteuid()==0 and socket.gethostname()=='it490server4' and
          os.environ.get('SUDO_USER')=='aiden','Use sudo on Server 4')
    check(not os.path.lexists('/run/applyweek-gateway-route') and
          'svc:applyweek' not in run('tailscale','serve','status','--json'),
          'Review routing before preparing the standby')
    run('systemctl','is-active','--quiet','applyweek-standby-web')
    addresses=run('ss','-Hlnt','sport = :9443').splitlines()
    check(len(addresses)==1 and addresses[0].split()[3]=='127.0.0.1:9443','Loopback origin required')
    for directory in [SITE,ETC,CLIENT]:
        for part in [directory,*directory.parents]:
            verify(part,True)
    for file in [ORIGINAL,TARGET,CLIENT/'client.json',CLIENT/'probe.php',SITE/'sample/version.txt']:
        verify(file)
    check((SITE/'sample/version.txt').read_text().strip()=='1.0.12','Review standby release')
    check(LINK.is_symlink() and os.readlink(LINK) in [str(ORIGINAL),str(TARGET)],'Unrecognized library')
    check((SITE/'testRabbitMQ.ini').resolve(strict=True)==ETC/'testRabbitMQ.ini' and
          (ETC/'testRabbitMQ.ini').read_bytes()==(CLIENT/'testRabbitMQ.ini').read_bytes(),
          'Review the disconnected placeholder')
    result=run('/usr/bin/php',CLIENT/'probe.php',CLIENT,as_web=True)
    check(result.startswith('PASS planner_ready '),'Require working planner response')


def install():
    os.umask(0o077)
    preflight()
    for suffix in ['.service','.timer']:
        path=UNIT/(NAME+suffix)
        data=(HERE/path.name).read_bytes()
        if not os.path.lexists(path):
            with path.open('xb') as handle:
                handle.write(data)
                os.fchmod(handle.fileno(),0o644)
        verify(path)
        check(path.read_bytes()==data,'Existing unit differs')
    run('systemctl','daemon-reload')
    original=Path(os.readlink(LINK))
    if original==ORIGINAL:
        relink(TARGET)
    try:
        run('systemctl','start',NAME+'.service')
        check(run('systemctl','show',NAME+'.service','-p','Result','--value')=='success','Planner check failed')
        run('systemctl','enable','--now',NAME+'.timer')
    except BaseException:
        if original==ORIGINAL:
            relink(ORIGINAL)
        raise
    print('PASS Server 4 private site library and read-only planner check. Gateway unchanged.')


if __name__=='__main__':
    try:
        install()
    except RuntimeError as error:
        sys.exit('STOP '+str(error))
    except Exception as error:
        sys.exit('STOP '+type(error).__name__+' during private website preparation')
