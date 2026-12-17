"""Server 4 only. Do not change the database, worker role or service advertisement."""
from http.client import HTTPSConnection
import json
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
TERM = Path('/run/applyweek-gateway-term')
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


def serving_result(result, now):
    require(result.returncode == 0 and 0 < len(result.stdout) <= 512)
    proof = json.loads(result.stdout)
    require(isinstance(proof, dict) and set(proof) == {'mode', 'writer', 'epoch', 'expires'}
            and proof['mode'] == 'active' and type(proof['writer']) is int
            and proof['writer'] in (49002, 49003)
            and type(proof['epoch']) is int and proof['epoch'] > 0
            and type(proof['expires']) is int and proof['expires'] >= now + 6)
    # Existing route.lua accepts a timestamp for 45 seconds and caches its
    # decision for at most 3 more. Shorten that period to stay inside the permit.
    return f"{proof['writer']} {proof['epoch']}", min(now, proof['expires'] - 49)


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
    result = subprocess.run(['/usr/bin/php', CLIENT/'probe.php', WEB, '--serving'], user=identity.pw_uid,
                            group=identity.pw_gid, extra_groups=[], cwd='/', env=ENV,
                            stdin=subprocess.DEVNULL, capture_output=True, timeout=34)
    return serving_result(result, int(time.time()))


def main(action):
    require(socket.gethostname() == 'it490server4' and os.geteuid() == 0)
    if action == 'original':
        publish(CHOICE, 'original')
        publish(READY, '0')
        publish(TERM, 'none')
        print('Gate set to the original Server 1 destination.')
        return
    if action == 'check' and not authorized():
        return
    require(action in ('check', 'authorize-active'))
    try:
        term, stamp = healthy()
        if action == 'authorize-active':
            publish(TERM, term)
        else:
            # A timer may renew a decision only for the same approved writer and epoch.
            entry = TERM.lstat()
            require(entry.st_uid == 0 and stat.S_ISREG(entry.st_mode)
                    and stat.S_IMODE(entry.st_mode) == 0o644
                    and TERM.read_text() == term+'\n' and authorized())
    except Exception:
        publish(READY, '0')
        raise
    publish(READY, str(stamp))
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
