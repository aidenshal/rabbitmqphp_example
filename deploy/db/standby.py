"""Install a fresh local Production receiver. Never replace a database or a system unit."""
import hashlib
import re
import os
from pathlib import Path
import pwd
import resource
import shutil
import socket
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'ha'))
from production_copy import (Database, check_source, execute, live_databases, require, secret,
                             seed_spare, verify)

USER = 'applyweek-hsb'
DATA = Path('/var/lib/applyweek-hsb')
ETC = Path('/etc/applyweek-hsb')
PROFILE = Path('/etc/apparmor.d/applyweek-hsb')
UNITS = Path('/etc/systemd/system')
DAEMON = 'applyweek-hsb.service'
TIMER = 'applyweek-hsb-check.timer'
PROBE = 'applyweek-hsb-check.service'
FILES = (DAEMON, TIMER, PROBE)


def systemctl(*args):
    execute(['/usr/bin/systemctl', *args], step='Systemd ' + ' '.join(args))


def write(path, data, mode):
    with path.open('xb') as output:
        output.write(data)
        os.fchmod(output.fileno(), mode)
        output.flush()
        os.fsync(output.fileno())


def preflight(primary):
    for path in [DATA, ETC, PROFILE, Path('/run/applyweek-hsb')] + [UNITS/name for name in FILES]:
        require(not os.path.lexists(path), 'Existing file or directory. Inspect ' + str(path))
    try:
        pwd.getpwnam(USER)
    except KeyError:
        pass
    else:
        raise RuntimeError('This service account exists. Check the existing installation.')
    return source_checks(primary)


def source_checks(primary):
    require(shutil.disk_usage(DATA.parent).free > 1024**3, 'Check disk space')
    memory = Path('/proc/meminfo').read_text().split('MemAvailable:')[1].split()[0]
    require(int(memory) > 640*1024, 'Check free memory before starting another instance')
    execute(['/usr/sbin/apparmor_parser', '-Q', '-T', str(ROOT/'deploy/db/standby-apparmor.conf')],
            step='Check separate AppArmor policy')
    collation = check_source(primary)
    ca = primary.sql('SELECT @@ssl_ca')
    require(ca and primary.sql('SELECT @@port') == '3306', 'Check MySQL TLS and port')
    ca_path = Path(primary.sql("SELECT @@datadir")) / ca
    require(ca_path.is_file() and ca_path.name == 'ca.pem', 'Check the local CA first')
    public_ca = ca_path.read_bytes()
    require(public_ca.startswith(b'-----BEGIN CERTIFICATE-----') and b'PRIVATE KEY' not in public_ca,
            'Expected only a public CA certificate')
    execute(['/usr/bin/systemd-analyze', 'verify', *[str(ROOT/'systemd'/name) for name in FILES]],
            step='Service unit validation')
    print('PASS source and standby prerequisites', flush=True)
    return collation, public_ca


def install():
    primary, spare = live_databases()
    collation, public_ca = preflight(primary)
    # Only the new service user can read the data. Root retains the management password.
    execute(['/usr/sbin/useradd', '--system', '--user-group', '--no-create-home',
             '--home-dir', str(DATA), '--shell', '/usr/sbin/nologin', USER], step='Create standby user')
    account = pwd.getpwnam(USER)
    run_as = dict(user=account.pw_uid, group=account.pw_gid, extra_groups=[])
    DATA.mkdir(mode=0o700)
    os.chown(DATA, account.pw_uid, account.pw_gid)
    ETC.mkdir(mode=0o700)
    os.chown(ETC, 0, account.pw_gid)
    ETC.chmod(0o750)
    write(ETC/'ca.pem', public_ca, 0o644)
    write(ETC/'standby.conf', (ROOT/'deploy/db/standby.conf').read_bytes(), 0o644)
    write(ETC/'production_copy.py', (ROOT/'ha/production_copy.py').read_bytes(), 0o600)
    password = secret()
    write(spare.config, ('[client]\npassword='+password+'\n').encode(), 0o600)
    write(PROFILE, (ROOT/'deploy/db/standby-apparmor.conf').read_bytes(), 0o644)
    execute(['/usr/sbin/apparmor_parser','-a','-T',str(PROFILE)], step='Load dedicated standby profile')
    finish(primary, spare, collation, run_as, password)


def resume_initialization():
    # Only the first, incomplete 97156de setup can use this path. Never reseed a live copy.
    primary, spare = live_databases()
    for path in [Path('/run/applyweek-hsb')] + [UNITS/name for name in FILES]:
        require(not os.path.lexists(path), 'Service already configured. Stop and inspect.')
    account = pwd.getpwnam(USER)
    require(account.pw_dir == str(DATA) and account.pw_shell == '/usr/sbin/nologin'
            and account.pw_uid != 0 and DATA.lstat().st_uid == account.pw_uid and not DATA.is_symlink()
            and ETC.lstat().st_uid == 0 and not ETC.is_symlink(), 'Check service ownership')
    for process in Path('/proc').glob('[0-9]*'):
        try:
            require(process.stat().st_uid != account.pw_uid, 'Wait for initialization to exit')
        except FileNotFoundError:
            continue
    collation, public_ca = source_checks(primary)
    require(not PROFILE.is_symlink() and PROFILE.lstat().st_uid == 0 and
            hashlib.sha256(PROFILE.read_bytes()).hexdigest() ==
            '951adbcd1ebed200fa82108e1da61cea96eb64cf01453e6c4f7dcb592f0f7ab8',
            'Unexpected profile version')
    require((ETC/'standby.conf').read_bytes() == (ROOT/'deploy/db/standby.conf').read_bytes()
            and (ETC/'production_copy.py').read_bytes() == (ROOT/'ha/production_copy.py').read_bytes()
            and (ETC/'ca.pem').read_bytes() == public_ca, 'Private files changed')
    match = re.fullmatch(r'\[client\]\npassword=(Aw8![0-9a-f]{26})\n',spare.config.read_text())
    require(match and spare.config.stat().st_mode & 0o077 == 0, 'Check private client file')
    first = DATA/'data'
    saved = DATA/'init-incomplete'
    require(first.is_dir() and not first.is_symlink() and not os.path.lexists(saved)
            and not os.path.lexists(first/'login') and not list(first.glob('copy-relay*')),
            'Existing database. Refusing to move it.')
    # This copy has never received an application row. Keep the original directory intact.
    first.rename(saved)
    write(ETC/'initial-profile', PROFILE.read_bytes(), 0o600)
    write(ETC/'new-profile', (ROOT/'deploy/db/standby-apparmor.conf').read_bytes(), 0o644)
    os.replace(ETC/'new-profile', PROFILE)
    execute(['/usr/sbin/apparmor_parser','-r','-T',str(PROFILE)], step='Update dedicated profile')
    run_as = dict(user=account.pw_uid,group=account.pw_gid,extra_groups=[])
    finish(primary, spare, collation, run_as, match[1])


def finish(primary, spare, collation, run_as, password):
    # The new account has no shell. Its private socket is inaccessible to other users.
    confined = ['/usr/bin/aa-exec','-p',USER,'--','/usr/sbin/mysqld']
    execute(confined+['--defaults-file='+str(ETC/'standby.conf'),'--validate-config'],
            step='Check MySQL configuration under the standby policy', **run_as)
    execute(confined+['--no-defaults','--initialize-insecure','--datadir='+str(DATA/'data'),
             '--skip-networking','--mysqlx=OFF','--skip-log-bin','--innodb-buffer-pool-size=32M',
             '--innodb-log-buffer-size=4M','--innodb-redo-log-capacity=16M'],
            step='Initialize an empty data directory', **run_as)
    for name in FILES:
        write(UNITS/name, (ROOT/'systemd'/name).read_bytes(), 0o644)
    systemctl('daemon-reload')
    complete = False
    try:
        systemctl('start', DAEMON)
        bootstrap = Database(spare.sock)
        bootstrap.wait()
        require(bootstrap.sql('SELECT @@server_id,@@skip_networking,@@datadir').split() ==
                ['49002','1',str(DATA/'data')+'/'], 'Wrong private socket')
        try:
            bootstrap.sql("SET GLOBAL super_read_only=OFF; SET GLOBAL read_only=OFF; "
                          f"ALTER USER 'root'@'localhost' IDENTIFIED BY '{password}'")
        finally:
            # On any failure the new server is stopped below.
            spare.sql('SET GLOBAL super_read_only=ON')
        print('PASS private socket and new service identity', flush=True)
        seed_spare(primary, spare, ETC/'ca.pem', collation)
        # Restart only this receiver. Check actual table data again before enabling boot.
        systemctl('restart', DAEMON)
        spare.wait()
        verify(primary, spare, compare=True)
        systemctl('start', PROBE)
        systemctl('enable', DAEMON, TIMER)
        systemctl('start', TIMER)
        systemctl('is-active', DAEMON, TIMER, 'mysql.service', 'applyweek-backend.service')
        complete = True
        print('PASS spare restart, source unchanged, periodic checks enabled')
    finally:
        if not complete:
            systemctl('disable','--now', TIMER, DAEMON)
            print('STOP standby disabled. Preserve its private files for diagnosis. Check the feed account.')


if __name__ == '__main__':
    if (socket.gethostname().split('.')[0] != 'it490server2' or os.geteuid() != 0
            or sys.argv[1:] not in (['check'], ['install'], ['resume-init'])):
        sys.exit('Administrator on Server 2 only. Use check or install.')
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0,0))
    try:
        if sys.argv[1] == 'check':
            preflight(live_databases()[0])
        elif sys.argv[1] == 'resume-init':
            resume_initialization()
        else:
            install()
    except RuntimeError as error:
        sys.exit('STOP '+str(error))
    except Exception as error:
        sys.exit('STOP '+type(error).__name__+' during standby preparation. Review locally.')
