"""Create one new LUKS2 image on Server 3. The operator enters the key in Terminal."""
from getpass import getpass
import hashlib
import os
from pathlib import Path
import pwd
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile

BASE = Path('/var/lib/applyweek-s3-seed')
SCRIPTS = Path(__file__).resolve().parent
ENV = {'PATH': '/usr/sbin:/usr/bin:/sbin:/bin', 'LC_ALL': 'C.UTF-8'}


def require(test, message):
    if not test:
        raise RuntimeError(message)


def run(*command, key=None, capture=False):
    return subprocess.run(command, input=key, check=True, env=ENV, cwd='/',
                          stdout=subprocess.PIPE if capture else None).stdout


def preflight(folder, digest):
    require(os.geteuid() == 0 and os.environ.get('SUDO_USER') == 'aidens'
            and socket.gethostname() == 'it490server3', 'Use sudo on Server 3 as aidens.')
    account = pwd.getpwnam('aidens')
    require(re.fullmatch(r'/dev/shm/aw-seed-[a-zA-Z0-9]{10}', str(folder))
            and folder.resolve() == folder and folder.stat().st_uid == account.pw_uid
            and folder.stat().st_mode & 0o777 == 0o700, 'Invalid temporary directory.')
    packet = folder / 'delivery'
    for p in [packet, folder/'private']:
        require(p.is_file() and not p.is_symlink() and p.stat().st_uid == account.pw_uid
                and p.stat().st_mode & 0o077 == 0, 'Check temporary file ownership.')
    require((folder/'private').stat().st_size == 64 and 48 < packet.stat().st_size <= 16777264,
            'Check encrypted input size.')
    # The operator pins the digest observed on the authenticated source connection.
    require(hashlib.sha256(packet.read_bytes()).hexdigest() == digest, 'Transfer mismatch.')
    require(shutil.disk_usage('/var/lib').free > 3*1024**3, 'Need 3 GiB free.')
    for tool in ['cryptsetup','mkfs.ext4','mount','umount','systemd-run','mountpoint']:
        require(shutil.which(tool, path=ENV['PATH']), 'Missing '+tool)
    return account


def create_image(image, mapper):
    # Only a brand-new regular file under a private root-owned path can be formatted.
    with image.open('xb') as out:
        os.posix_fallocate(out.fileno(), 0, 1024**3)
    require(image.is_file() and not image.is_symlink(), 'Expected a fresh regular file.')
    require(sys.stdin.isatty() and sys.stdout.isatty(), 'A private interactive terminal is required.')
    print('Choose a unique vault passphrase of at least 16 characters. Save it in your password manager.')
    print('Only you can reopen this snapshot. Nothing you type here is echoed.')
    while True:
        key = getpass('New vault passphrase: ')
        if len(key) >= 16 and key == getpass('Confirm vault passphrase: '):
            break
        print('Too short or did not match. Try again.')
    run('cryptsetup','luksFormat','--type','luks2','--pbkdf','argon2id',
        '--pbkdf-memory','131072','--pbkdf-parallel','1','--key-file','-',image, key=key.encode())
    run('cryptsetup','open','--type','luks2','--key-file','-',image,mapper,key=key.encode())


def main(folder, digest):
    os.umask(0o077)
    user = preflight(folder, digest)
    BASE.mkdir(mode=0o711, exist_ok=True)
    require(BASE.resolve() == BASE and BASE.stat().st_uid == 0
            and BASE.stat().st_mode & 0o022 == 0, 'Unsafe vault parent.')
    os.chmod(BASE, 0o711)
    require(not (BASE/'verified').exists(), 'A verified seed already exists. Leaving it alone.')
    folder_id = secrets.token_hex(6)
    mapper = 'aw-seed-'+folder_id
    device = Path('/dev/mapper') / mapper
    require(not os.path.lexists(device), 'Mapper name in use.')
    image = BASE / (mapper+'.luks')
    mount = Path(tempfile.mkdtemp(dir=BASE, prefix='mount-'))
    print('Creating new, private encrypted image', image, flush=True)
    create_image(image, mapper)
    try:
        require(device.is_block_device(), 'New encrypted mapper unavailable.')
        run('mkfs.ext4','-q','-m','0',device)
        run('mount','-o','nodev,nosuid,noexec',device,mount)
        try:
            run('mountpoint','-q',mount)
            os.chmod(mount, 0o711)
            store = mount/'store'
            store.mkdir(mode=0o700)
            os.chown(store, user.pw_uid, user.pw_gid)
            # The transient unit runs as the normal operator. No network and no swap for the importer.
            run('systemd-run','--quiet','--collect','--wait','--pipe','--unit='+mapper,
                '--uid='+user.pw_name, '--gid='+str(user.pw_gid), '--setenv=HOME='+user.pw_dir,
                '--working-directory='+str(store), '-p','PrivateNetwork=yes','-p','NoNewPrivileges=yes',
                '-p','MemorySwapMax=0','-p','LimitCORE=0','-p','UMask=0077',
                '-p','ProtectSystem=strict','-p','ReadWritePaths='+str(store),
                '/bin/bash',SCRIPTS/'load-private.sh',folder,digest)
        finally:
            run('umount',mount)
    finally:
        run('cryptsetup','close',mapper)
    mount.rmdir()
    run('cryptsetup','isLuks','--type','luks2',image)
    require(not device.exists(), 'Check the private mapper.')
    with (BASE/'verified').open('x') as record:
        record.write(image.name+'\n')
    print('PASS verified LUKS2 image closed. Seed only. No sync, failover or service restart.')


if __name__ == '__main__':
    try:
        main(Path(sys.argv[1]), sys.argv[2])
    except RuntimeError as e:
        sys.exit('STOP '+str(e))
    except (OSError, subprocess.SubprocessError, IndexError, KeyboardInterrupt):
        sys.exit('STOP Check the last step. Existing databases were not changed. Retain the vault passphrase.')
