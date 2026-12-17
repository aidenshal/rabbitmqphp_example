"""One-time Server 2 to Server 3 broker enrollment. Never enable the serving worker."""
import importlib.util
import json
import os
from pathlib import Path
import pwd
import re
import resource
import socket
import stat
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('handoff', HERE/'handoff.py')
r = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r)
DEST = r.VAULT/'standby/worker.json'
SOURCE = r.AUTHORIZED.parent/'worker.json'
# Use the same sealed box primitive as the PHP clients. No secrets in process arguments.
PHP = {
    'seal': '$k=fread(STDIN,32); echo sodium_crypto_box_seal(stream_get_contents(STDIN),$k);',
    'open': '$k=fread(STDIN,64); $p=sodium_crypto_box_seal_open(stream_get_contents(STDIN),$k);'
            'if($p===false)exit(1);echo $p;',
}


def box(action, key, data):
    result = subprocess.run(['/usr/bin/php','-n','-r',PHP[action]], cwd='/', env=r.ENV,
                            input=key+data, capture_output=True, timeout=10)
    r.check(result.returncode == 0 and result.stdout, 'Check encrypted envelope')
    return result.stdout


def exclusive(path, data, public_group=None):
    with path.open('xb') as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
        if public_group:
            os.fchown(stream.fileno(), 0, pwd.getpwnam(public_group).pw_gid)
            os.fchmod(stream.fileno(), 0o640)


def vault():
    source = subprocess.check_output(['/usr/bin/findmnt','-no','SOURCE','-M',r.VAULT],
                                     env=r.ENV,timeout=5).strip()
    info = DEST.parent.lstat()
    r.check(source == b'/dev/mapper/applyweek-receiver' and r.VAULT.is_mount()
            and stat.S_ISDIR(info.st_mode) and DEST.parent.resolve() == DEST.parent
            and info.st_uid == 0 and stat.S_IMODE(info.st_mode) == 0o700,
            'Require the private receiver mount')
    r.ctl('is-active','--quiet',r.WORKER)
    r.ctl('is-active','--quiet','applyweek-receiver-check.timer')
    r.Endpoint(r.S3).locked()


def check_packet(plain, run):
    message = json.loads(plain)
    r.check(set(message) == {'id','time','worker'} and message['id'] == run
            and type(message['time']) == int and -30 <= time.time()-message['time'] <= 1200,
            'Expired or unrelated enrollment')
    worker = message['worker']
    r.check(set(worker) == {'password','worker_key','user'} and worker['user'] == 'aw_worker'
            and re.fullmatch('[0-9a-f]{64}',worker['password'])
            and re.fullmatch('[0-9a-f]{128}',worker['worker_key']), 'Wrong broker identity')
    pair = bytes.fromhex(worker['worker_key'])
    r.check(r.public(r.x25519.X25519PrivateKey.from_private_bytes(pair[:32])) == pair[32:].hex(),
            'Check the broker key pair')
    return r.encode(worker)


def incoming(expected):
    # The digest arrives independently through pinned SSH from Server 2.
    fd = os.open(HERE/'incoming.box', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as f:
        info = os.fstat(fd)
        r.check(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size < 2048
                and info.st_uid == pwd.getpwnam(r.USERS[r.S3]).pw_uid
                and stat.S_IMODE(info.st_mode) == 0o600,'Check encrypted staging file')
        packet = f.read(2048)
    r.check(r.sha(packet) == expected, 'Encrypted packet digest differs')
    return packet


def main():
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0,0))
    action, run, *args = sys.argv[1:]
    node = r.HOSTS[socket.gethostname()]
    r.check(os.geteuid() == os.getegid() == 0 and os.environ.get('SUDO_USER') == r.USERS[node]
            and re.fullmatch('[0-9a-f]{32}',run) and
            (action,node,len(args)) in [('request',r.S3,0),('seal',r.S2,1),('receive',r.S3,1)],
            'Check operator, arguments and host')
    r.check(not os.path.lexists(r.TICKET) and not os.path.lexists(r.STATE),
            'Keep separate from any role operation')
    r.staged(node)
    base = Path('/run/applyweek-enroll-'+run)
    key = base.with_suffix('.key')
    public = base.with_suffix('.pub')
    if node == r.S2:
        r.ctl('is-active','--quiet',r.OBSERVE)
        r.ctl('is-active','--quiet',r.BACKEND)
        r.check(re.fullmatch('[0-9a-f]{64}',args[0]), 'Check receiver public key')
        r.enrollment(node,run)
        data = r.encode({'id':run,'time':int(time.time()),'worker':json.loads(r.private(SOURCE))})
        check_packet(data,run)
        packet = box('seal', bytes.fromhex(args[0]), data)
        exclusive(base.with_suffix('.box'), packet, r.USERS[node])
        print('PASS sealed only the Production broker worker identity for Server 3.')
        return
    vault()
    r.check(not os.path.lexists(DEST), 'Preserve the existing enrollment')
    if action == 'request':
        pair = r.x25519.X25519PrivateKey.generate()
        exclusive(key, r.secret(pair)+bytes.fromhex(r.public(pair)))
        exclusive(public, r.public(pair).encode(), r.USERS[node])
        print('PASS private receiver ready. One-time public key available over SSH.')
        return
    r.check(0 <= time.time()-key.stat().st_mtime <= 1800, 'Check receiver request age')
    pair = r.private(key)
    r.check(len(pair)==64 and pair[32:].hex()==public.read_text(), 'Check one-time key')
    worker = check_packet(box('open',pair,incoming(args[0])),run)
    vault()
    exclusive(DEST, worker)
    r.check(r.private(DEST) == worker, 'Check enrollment on encrypted disk')
    r.enrollment(r.S3,run)
    key.unlink()
    public.unlink()
    r.staged(r.S3)
    vault()
    print('PASS encrypted disk copy verified, one-time transfer key removed, writer still locked.')
    print('PASS serving worker static and inactive. No activation, message or role change.')


if __name__ == '__main__':
    try:
        main()
    except r.Hold as exc:
        sys.exit('HOLD '+str(exc))
    except Exception as exc:
        sys.exit('HOLD '+type(exc).__name__+'. Inspect the setup before retrying.')
