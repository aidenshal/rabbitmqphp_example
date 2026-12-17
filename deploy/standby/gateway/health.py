"""Server 4 only. Do not change the database, worker role or service advertisement."""
from http.client import HTTPSConnection
import os
from pathlib import Path
import pwd
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import time

CHOICE = Path('/run/applyweek-gateway-route')
READY = Path('/run/applyweek-gateway-ready')
CLIENT = Path('/etc/applyweek-ha/client')
WEB = Path('/srv/applyweek-standby/web/1.0.12')
CERT = Path('/etc/applyweek-gateway/standby.crt')
ENV = {'PATH': '/usr/sbin:/usr/bin:/sbin:/bin', 'LC_ALL': 'C'}


def publish(path, value):
    with tempfile.NamedTemporaryFile(dir='/run', delete=False) as f:
        f.write((value+'\n').encode())
        f.flush()
        os.fchmod(f.fileno(), 0o644)
    os.replace(f.name, path)


def require(ok):
    if not ok:
        raise RuntimeError('Check the local website and Production backend.')


def authorized():
    if not os.path.lexists(CHOICE):
        return False
    mode = CHOICE.lstat()
    require(mode.st_uid == 0 and stat.S_ISREG(mode.st_mode) and stat.S_IMODE(mode.st_mode) == 0o644)
    return CHOICE.read_bytes() == b'local\n'


def healthy():
    # Keep the private site disconnected until its actual library points to the
    # same reviewed client we are checking. A passing sidecar alone is insufficient.
    require((WEB/'rabbitMQLib.inc').resolve(strict=True) == CLIENT/'rabbitMQLib.inc')
    connection = HTTPSConnection('127.0.0.1', 9443, timeout=4, context=ssl.create_default_context(cafile=CERT))
    try:
        connection.request('GET', '/login.php')
        response = connection.getresponse()
        require(response.status == 200 and b'<form action="login.php"' in response.read(65536))
    finally:
        connection.close()

    identity = pwd.getpwnam('applyweek-web4')
    # Use the web root's actual library and production INI with the same OS identity.
    result = subprocess.run(['/usr/bin/php', CLIENT/'probe.php', WEB], user=identity.pw_uid,
                            group=identity.pw_gid, extra_groups=[], cwd='/', env=ENV,
                            stdin=subprocess.DEVNULL, capture_output=True, timeout=34)
    require(result.returncode == 0 and result.stdout.startswith(b'PASS planner_ready '))


def main(action):
    require(socket.gethostname() == 'it490server4' and os.geteuid() == 0)
    if action == 'original':
        publish(CHOICE, 'original')
        publish(READY, '0')
        print('Gate set to the original Server 1 destination.')
        return
    if action == 'check' and not authorized():
        return
    require(action in ('check', 'authorize-active'))
    try:
        healthy()
    except Exception:
        publish(READY, '0')
        raise
    publish(READY, str(int(time.time())))
    if action == 'authorize-active':
        publish(CHOICE, 'local')
        print('Authorized local routing on Server 4 while readiness remains current.')


if __name__ == '__main__':
    try:
        if len(sys.argv) != 2:
            sys.exit(2)
        main(sys.argv[1])
    except Exception:
        sys.exit('HOLD check Server 4 origin, Production client and active worker.')
