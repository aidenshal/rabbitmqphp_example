"""One-time update of the staged serving proof. Run check first, then apply on 4, 1 and 2."""
import fcntl
import hashlib
import os
from pathlib import Path
import pwd
import resource
import socket
import stat
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
CLIENT = Path('/etc/applyweek-ha/client/probe.php')
COLLECTOR = Path('/etc/applyweek-ha/collector/probe.php')
GATEWAY = Path('/etc/applyweek-gateway/health.py')
WORKER = Path('/opt/applyweek-quorum-worker/live_worker.php')
ORIGINAL = 'applyweek-backend.service'
OBSERVER = 'applyweek-quorum-observe.service'
ACTIVE = 'applyweek-quorum-worker.service'
USERS = {'it490server': 'aiden_shal', 'it490server4': 'aiden', 'it490server2': 'aiden_shal'}
TARGETS = {
    'it490server4': [(GATEWAY, 'root'), (CLIENT, 'applyweek-web4'), (COLLECTOR, 'aiden')],
    'it490server': [(CLIENT, 'www-data')],
    'it490server2': [(WORKER, 'root')]
}
# The first digest in each pair matches both b967cf8 and c1f8e355.
PINS = {
    'health.py': ('7163b0a24d4229dcd3aa7662037fcd3ea41b598cf77cecd5f13449bc55269537',
                  'bb3e685a2abb26b186943608e8bc7cb7a27da1d8713fa6000848c9a7d59c46d3'),
    'probe.php': ('624eba7e92008435d7dfc1f984483e98bac32dd868aed7659d6e79094e7ccddd',
                  'd0501fcf854ad54aa3135928671860c3a6b6701f635cc192a0d4f86fa89e06c3'),
    'live_worker.php': ('6418e067b02ebfeadc997b3650504e08d4ab308fe40c3311c775bb0c7254682b',
                        '987a985c47a568362b4e7f42793d7986ba1f0962875ef848838c900ab7011893')
}
UNITS = {
    OBSERVER: 'c9ddfbb1ff0ca8fd0a489f2171add47ef78143a6eda403229916c4b81cb9d609',
    ACTIVE: '69ad27deb94c03a3aaba9f0f3b7ead576bb95edecb099efe7c39f55c4cae4853'
}
ENV = {'PATH': '/usr/sbin:/usr/bin:/sbin:/bin', 'LC_ALL': 'C'}


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def run(*args, data=b''):
    result = subprocess.run(args, input=data, cwd='/', env=ENV, capture_output=True, timeout=40)
    require(result.returncode == 0, 'Check '+str(args[0])+' and the relevant service journal')
    return result.stdout.decode().strip()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def folder(path):
    for directory in [path, *path.parents]:
        info = directory.lstat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022,
                'Review parent directory '+str(directory))


def read(path, gid=None, mode=None):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and 0 < info.st_size < 65536,
                'Expected a small regular file at '+str(path))
        if gid is not None:
            require(info.st_uid == 0 and info.st_gid == gid and stat.S_IMODE(info.st_mode) == mode,
                    'Review ownership and mode of '+str(path))
        return stream.read(65536)


def candidate(name):
    path = HERE.parent/'gateway'/name if name == 'health.py' else HERE/name
    data = read(path)
    require(digest(data) == PINS[name][1], 'Wrong replacement digest for '+name)
    if name.endswith('.py'):
        compile(data, name, 'exec')
    else:
        run('/usr/bin/php', '-n', '-l', data=data)
    return data


def plan(host):
    files = []
    for target, account in TARGETS[host]:
        folder(target.parent)
        gid = pwd.getpwnam(account).pw_gid
        private = target in (CLIENT, COLLECTOR)
        require((gid > 0) == private, 'Review the service group for '+account)
        mode = 0o640 if private else 0o644
        parent = target.parent.stat()
        require(parent.st_gid == gid and stat.S_IMODE(parent.st_mode) == (0o750 if private else 0o755),
                'Review installed directory permissions for '+str(target))
        old = read(target, gid, mode)
        require(digest(old) == PINS[target.name][0], 'One-time update requires the original '+str(target))
        files.append((target, gid, mode, old, candidate(target.name)))
    return files


def service(unit):
    props = 'LoadState,ActiveState,SubState,WorkingDirectory,MainPID,FragmentPath,DropInPaths,NeedDaemonReload'
    values = run('systemctl', 'show', '--all', '--property='+props, unit)
    state = dict(line.split('=', 1) for line in values.splitlines() if '=' in line)
    require(state.get('LoadState') == 'loaded', 'Expected installed '+unit)
    return state


def running(unit):
    state = service(unit)
    require(state['ActiveState'] == 'active' and state['SubState'] == 'running'
            and int(state['MainPID']) > 1, 'Expected running '+unit)
    return state


def guard(host, original_pid=None, need_observer=True):
    if host != 'it490server2':
        require('svc:applyweek' not in run('tailscale', 'serve', 'status', '--json'),
                'Keep the shared service unadvertised during this update')
        running('applyweek-gateway.service')
        if host == 'it490server4':
            for suffix in ('route', 'ready', 'term'):
                require(not os.path.lexists('/run/applyweek-gateway-'+suffix), 'Review existing route state')
            for suffix in ('timer', 'service'):
                require(service('applyweek-gateway-check.'+suffix)['ActiveState'] == 'inactive',
                        'Keep gateway route checks inactive')
            running('applyweek-standby-web.service')
        return None

    for name in ('/etc/applyweek-quorum-worker/authorized', '/run/applyweek-ha/permit.json'):
        require(not os.path.lexists(name), 'Refusing an authorized installation')
    primary = running(ORIGINAL)
    app = Path(primary['WorkingDirectory'])
    require(app.parent == Path('/opt/applyweek/workers') and app.name.startswith('prod.')
            and original_pid in (None, primary['MainPID']), 'Original Production worker changed')
    for unit, expected in UNITS.items():
        path = Path('/etc/systemd/system')/unit
        folder(path.parent)
        state = service(unit)
        require(digest(read(path, 0, 0o644)) == expected and state['FragmentPath'] == str(path)
                and not state['DropInPaths'] and state['NeedDaemonReload'] == 'no',
                'Review systemd settings for '+unit)
        if unit == ACTIVE:
            require(state['ActiveState'] == 'inactive' and state['MainPID'] == '0',
                    'Never update an active quorum worker')
        elif need_observer:
            require(state['ActiveState'] == 'active' and state['SubState'] == 'running'
                    and state['WorkingDirectory'] == str(WORKER.parent) and int(state['MainPID']) > 1,
                    'Expected a running isolated observer')
    return primary['MainPID']


def replace(path, gid, mode, before, after):
    # Each rename stays on the same filesystem and preserves the installer permissions.
    folder(path.parent)
    with tempfile.TemporaryDirectory(dir=path.parent) as private:
        tmp = Path(private)/'candidate'
        with tmp.open('xb') as out:
            out.write(after)
            out.flush()
            os.fchown(out.fileno(), 0, gid)
            os.fchmod(out.fileno(), mode)
            os.fsync(out.fileno())
        require(read(tmp, gid, mode) == after and read(path, gid, mode) == before,
                'Refusing to replace a changed file at '+str(path))
        os.replace(tmp, path)


def restart_observer(original_pid, recovery=False):
    guard('it490server2', original_pid, need_observer=not recovery)
    previous = service(OBSERVER)['MainPID']
    run('systemctl', '--job-mode=fail', 'restart' if recovery else 'try-restart', OBSERVER)
    pid = running(OBSERVER)['MainPID']
    time.sleep(5)
    guard('it490server2', original_pid)
    require(pid != previous and running(OBSERVER)['MainPID'] == pid,
            'Observer restart did not stabilize')


def save(files):
    directory = Path('/var/backups')
    folder(directory)
    backup = Path(tempfile.mkdtemp(prefix='applyweek-serving-proof-', dir=directory))
    for path, _, _, old, _ in files:
        saved = backup/(path.parent.name+'-'+path.name)
        with saved.open('xb') as stream:
            stream.write(old)
            stream.flush()
            os.fsync(stream.fileno())
        require(read(saved, 0, 0o600) == old, 'Backup verification failed')
    print('Verified private backup', backup, flush=True)


def apply(host, files, primary):
    save(files)
    changed = []
    attempted = False
    try:
        for item in files:
            guard(host, primary)
            changed.append(item)
            replace(*item)
        for path, gid, mode, _, new in files:
            require(read(path, gid, mode) == new, 'Installed content check failed')
        if host == 'it490server2':
            attempted = True
            restart_observer(primary)
        guard(host, primary)
    except BaseException as reason:
        try:
            # Never overwrite a third version, interrupt a serving worker or alter its permit.
            guard(host, primary, need_observer=not attempted)
            for path, gid, mode, old, new in reversed(changed):
                if read(path, gid, mode) != old:
                    replace(path, gid, mode, new, old)
                require(read(path, gid, mode) == old, 'Rollback verification failed')
            if attempted:
                restart_observer(primary, recovery=True)
        except BaseException:
            raise RuntimeError('Automatic recovery blocked. Preserve the backup and inspect local state') from None
        raise RuntimeError('Original files restored after '+type(reason).__name__+'. Check service state') from None
    print('PASS reviewed serving proof installed on', host,
          'and only the observer restarted' if attempted else 'without restarting services')


def main(action):
    host = socket.gethostname()
    require(action in ('check', 'apply') and host in USERS and sys.platform == 'linux'
            and os.geteuid() == 0 and os.getegid() == 0 and os.environ.get('SUDO_USER') == USERS[host],
            'Use sudo with check or apply on the intended host')
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    lock = TARGETS[host][0][0].parent
    folder(lock)
    fd = os.open(lock, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        files = plan(host)
        primary = guard(host)
        print('PASS verified old and new digests, permissions and service state on', host, flush=True)
        if action == 'apply':
            apply(host, files, primary)
    finally:
        os.close(fd)


if __name__ == '__main__':
    try:
        main(sys.argv[1] if len(sys.argv) == 2 else '')
    except RuntimeError as error:
        sys.exit('HOLD '+str(error))
    except Exception as error:
        sys.exit('HOLD '+type(error).__name__+' while checking the private update')
