"""Pre-stage reviewed code only. No credentials, tickets, permits, worker start or SQL."""
import importlib.util
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('handoff', HERE/'handoff.py')
r = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r)


def directory(path):
    info = path.lstat()
    r.check(stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022
            and path.resolve() == path, 'Check protected directory '+str(path))


def plan(node):
    files = {r.SCRIPT: (HERE/'handoff.py').read_bytes()}
    for name, digest in r.DEFINITIONS[node].items():
        if node == r.S2 and name in (r.LIVE, r.OBSERVE):
            r.reviewed(r.UNIT_DIR/name, digest)
            continue
        content = (HERE/name).read_bytes()
        r.check(r.sha(content) == digest, 'Review unit '+name)
        files[r.UNIT_DIR/name] = content
    for name, digest in r.PHP_FILES.items():
        if node == r.S2:
            r.reviewed(r.CODE/name, digest)
            continue
        if name == 'live_worker.php':
            content = (HERE.parent/'worker'/name).read_bytes()
        else:
            # Reuse exactly the dispatcher that the isolated standby service has loaded.
            path = Path('/opt/applyweek-standby-worker')/name
            r.reviewed(path, digest)
            content = path.read_bytes()
        r.check(r.sha(content) == digest, 'Review code '+name)
        subprocess.run(['/usr/bin/php','-n','-l'],input=content,check=True,capture_output=True,timeout=10)
        files[r.CODE/name] = content
    return files


def guard(node):
    for path in (r.STATE, r.PERMIT, r.AUTHORIZED, r.TICKET):
        r.check(not os.path.lexists(path), 'Already prepared or authorized. Inspect state first.')
    if node == r.S3:
        r.check(r.VAULT.is_mount() and not os.path.lexists(r.VAULT/'standby/worker.json'),
                'Require an unlocked receiver before broker enrollment')
        directory(r.VAULT/'standby')
    services = [r.BACKEND, r.OBSERVE] if node == r.S2 else [r.WORKER, 'applyweek-receiver-check.timer']
    for unit in services + [r.SERVICES[node]]:
        r.ctl('is-active','--quiet',unit)
    for name in r.DEFINITIONS[node]:
        if name == r.OBSERVE:
            continue
        path = r.UNIT_DIR/name
        if os.path.lexists(path):
            r.inactive(name)
        else:
            # Reject a shadow unit installed by another package or administrator.
            result = subprocess.run(['/usr/bin/systemctl','show',name,'-p','LoadState','--value'],
                                    env=r.ENV,capture_output=True,timeout=10)
            r.check(result.returncode in (0,4) and result.stdout.strip() == b'not-found',
                    'Unexpected existing unit '+name)


def stage(action):
    node = r.HOSTS[socket.gethostname()]
    r.check(action in ('check','install') and os.geteuid() == 0 and os.getegid() == 0 and
            os.environ.get('SUDO_USER') == r.USERS[node], 'Use sudo with check or install')
    os.umask(0o077)
    guard(node)
    files = plan(node)
    folders = [r.SCRIPT.parent]
    if node == r.S3:
        folders += [r.CODE, r.CODE/'logging', r.AUTHORIZED.parent]
    for folder in [Path('/etc'), Path('/opt'), r.UNIT_DIR, *folders]:
        if os.path.lexists(folder):
            directory(folder)
    for path, data in files.items():
        if os.path.lexists(path):
            r.reviewed(path, r.sha(data))
    if action == 'check':
        print('PASS local staging inputs only. No files installed or credentials checked.')
        return
    for folder in folders:
        if not os.path.lexists(folder):
            folder.mkdir()
            folder.chmod(0o700 if folder in (r.SCRIPT.parent, r.AUTHORIZED.parent) else 0o755)
        directory(folder)
    for path, data in files.items():
        directory(path.parent)
        if not os.path.lexists(path):
            with path.open('xb') as out:
                out.write(data)
                out.flush()
                os.fchmod(out.fileno(), 0o644)
                os.fsync(out.fileno())
        r.reviewed(path, r.sha(data))
    subprocess.run(['systemd-analyze','verify',*[str(r.UNIT_DIR/name) for name in r.DEFINITIONS[node]]],
                   check=True,timeout=60,capture_output=True)
    r.ctl('daemon-reload')
    guard(node)
    r.staged(node)
    print('PASS local definitions staged. No service started, writer authorized or credential copied.')


if __name__ == '__main__':
    try:
        stage(sys.argv[1] if len(sys.argv) == 2 else '')
    except r.Hold as error:
        sys.exit('HOLD '+str(error))
    except Exception as error:
        sys.exit('HOLD '+type(error).__name__+'. Check existing files, unit definitions and systemd state.')
