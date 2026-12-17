"""Prepare private Production RPC clients. Keep all serving applications unchanged."""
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

ROOT = Path('/etc/applyweek-ha')
HERE = Path(__file__).resolve().parent
SOURCES = {'rabbitMQLib.inc': HERE/'rabbitMQLib.inc',
           'testRabbitMQ.ini': HERE/'testRabbitMQ.ini.example',
           'probe.php': HERE.parent/'worker/probe.php'}
# role, application user, private directory
TARGETS = {
    'it490server': [('aw_web', 'www-data', 'client')],
    'it490server4': [('aw_web', 'applyweek-web4', 'client'),
                     ('aw_collector', 'aiden', 'collector')]
}
ENV = {'PATH': '/usr/sbin:/usr/bin:/sbin:/bin', 'LC_ALL': 'C'}


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def credential(data, role):
    settings = json.loads(data)
    require(isinstance(settings, dict) and set(settings) == {'user', 'password', 'worker_public'}
            and settings['user'] == role
            and all(isinstance(settings[key], str) and re.fullmatch(r'[0-9a-f]{64}', settings[key])
                    for key in ('password', 'worker_public')), 'Check the client role and key format')
    return settings


def read_private(path, owner):
    require(path.is_absolute(), 'Pass absolute credential paths')
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as f:
        info = os.fstat(f.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid in (0, owner)
                and stat.S_IMODE(info.st_mode) in (0o400, 0o600) and 0 < info.st_size <= 1024,
                'Check source permissions. Expected private regular files with mode 0400 or 0600')
        return f.read(1025)


def check_path(path, gid, mode, folder=False):
    info = path.lstat()
    right_type = stat.S_ISDIR(info.st_mode) if folder else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    require(right_type and info.st_uid == 0 and info.st_gid == gid and stat.S_IMODE(info.st_mode) == mode,
            'Check root ownership, group and mode of '+str(path))


def directory(path, gid, mode):
    if not os.path.lexists(path):
        path.mkdir(mode=0o700)
        os.chown(path, 0, gid)
        path.chmod(mode)
    check_path(path, gid, mode, folder=True)


def install_file(path, data, gid):
    if not os.path.lexists(path):
        with path.open('xb') as f:
            f.write(data)
            f.flush()
            os.fchown(f.fileno(), 0, gid)
            os.fchmod(f.fileno(), 0o640)
    check_path(path, gid, 0o640)
    require(data == path.read_bytes(), 'Existing file differs. Keep for operator review: '+str(path))


def php(account, *args):
    # Drop all supplementary groups for each probe, including when invoked with sudo.
    options = {}
    if os.geteuid() == 0:
        options = dict(user=account.pw_uid, group=account.pw_gid, extra_groups=[])
    else:
        require(os.geteuid() == account.pw_uid, 'Wrong OS identity for this probe')
    result = subprocess.run(['/usr/bin/php', '-d', 'display_errors=0', '-d', 'log_errors=0', *args],
                            env=ENV, cwd='/', stdin=subprocess.DEVNULL, capture_output=True,
                            timeout=40, **options)
    require(result.returncode == 0, 'Check PHP modules, role, worker and private broker path for '+account.pw_name)
    return result.stdout


def install(host, targets, sources):
    require(os.geteuid() == 0, 'Use local sudo for installation')
    require(len(sources) == len(targets), 'Provide the web file on Server 1 or web and collector files on Server 4')
    owner = pwd.getpwnam('aiden_shal' if host == 'it490server' else 'aiden').pw_uid
    validated = []
    for (role, user, subdir), source in zip(targets, sources):
        settings = credential(read_private(Path(source), owner), role)
        account = pwd.getpwnam(user)
        require(account.pw_uid > 0 and account.pw_gid > 0, 'Use a non-root application identity')
        validated.append((account, subdir, settings))
    require(len({settings['worker_public'] for _, _, settings in validated}) == 1
            and len({settings['password'] for _, _, settings in validated}) == len(targets)
            and len({a.pw_gid for a, _, _ in validated}) == len(targets),
            'Check distinct accounts and a common worker public key')
    files = {name: path.read_bytes() for name, path in SOURCES.items()}
    directory(ROOT, 0, 0o755)
    for account, subdir, settings in validated:
        path = ROOT/subdir
        directory(path, account.pw_gid, 0o750)
        for name, data in files.items():
            install_file(path/name, data, account.pw_gid)
        for name in ('rabbitMQLib.inc', 'probe.php'):
            php(account, '-l', path/name)
        php(account, '-r', 'exit(extension_loaded("amqp") && extension_loaded("sodium") ? 0 : 1);')
        install_file(path/'client.json', json.dumps(settings, sort_keys=True).encode(), account.pw_gid)
        print('PASS staged private client for', account.pw_name, 'in', path)
    print('PASS serving files and routes unchanged. No message sent.')


def probe(targets, selected):
    require(selected in ([], ['web'], ['collector']), 'Choose web, collector or no filter')
    check_path(ROOT, 0, 0o755, folder=True)
    count = 0
    for role, user, subdir in targets:
        if selected and role != 'aw_'+selected[0]:
            continue
        account = pwd.getpwnam(user)
        if os.geteuid() not in (0, account.pw_uid):
            continue
        path = ROOT/subdir
        check_path(path, account.pw_gid, 0o750, folder=True)
        for name in [*SOURCES, 'client.json']:
            check_path(path/name, account.pw_gid, 0o640)
        credential((path/'client.json').read_bytes(), role)
        answer = php(account, path/'probe.php', path)
        require(answer in [b'PASS planner_ready through the Production queue. Listings present '+value+b'.\n'
                           for value in (b'yes', b'no')], 'Unexpected readiness result')
        print(account.pw_name, answer.decode().strip())
        count += 1
    require(count > 0, 'No eligible local client for the requested role')


def main(args):
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    host = socket.gethostname()
    require(host in TARGETS and args and args[0] in ('install', 'probe'),
            'Run install or probe on Server 1 or Server 4')
    if args[0] == 'install':
        install(host, TARGETS[host], args[1:])
    else:
        probe(TARGETS[host], args[1:])


if __name__ == '__main__':
    try:
        main(sys.argv[1:])
    except RuntimeError as error:
        sys.exit('HOLD '+str(error))
    except Exception:
        sys.exit('HOLD check private source files, OS identities and the installed PHP runtime.')
