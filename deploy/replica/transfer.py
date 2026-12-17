"""Relay one sealed snapshot via host-checked SSH. No database credentials on the Mac."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys

HERE = Path(__file__).resolve().parent
COMMON = ['ssh','-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','UpdateHostKeys=no',
          '-o','ClearAllForwardings=yes','-o','ConnectTimeout=12']
SOURCE = COMMON + ['-T','-S',f'/tmp/applyweek-seed-{os.getuid()}','aiden_shal@192.168.64.9']
TARGET = COMMON + ['-T','aidens@100.95.194.75']


def remote(host, command, data=b''):
    result = subprocess.run(host+[command], input=data, stdout=subprocess.PIPE, timeout=100, check=True)
    return result.stdout


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def pinned(directory, files):
    values = [hashlib.sha256((HERE/name).read_bytes()).hexdigest()+'  '+name for name in files]
    return 'cd '+directory+' && printf "%s\\n" '+shlex.join(values)+' | sha256sum -c --status && '


def transfer(src, dst, launcher):
    require(re.fullmatch(r'/home/aiden_shal/\.applyweek-seed\.[A-Za-z0-9]{8}', src), 'Unrecognized source folder')
    require(re.fullmatch(r'/home/aidens/\.applyweek-replica\.[A-Za-z0-9]{8}', dst), 'Unrecognized target folder')
    require(not os.path.lexists(launcher), 'Keep the existing launcher. Inspect its result first.')
    source = pinned(src,['export.php'])
    target = pinned(dst+'/deploy/replica',['receive.php','schema.sql','load-private.sh','vault.py'])
    remote(SOURCE, source+"test $(hostname -s) = it490server2")
    work = remote(TARGET, target+'test ! -e /var/lib/applyweek-s3-seed/verified && mktemp -d /dev/shm/aw-seed-XXXXXXXXXX').decode().strip()
    require(re.fullmatch(r'/dev/shm/aw-seed-[A-Za-z0-9]{10}',work), 'Invalid RAM path')
    clean = 'unlink '+work+'/private && unlink '+work+'/delivery && rmdir '+work
    try:
        public = remote(TARGET,target+'php receive.php key '+work).decode().strip()
        require(re.fullmatch('[a-f0-9]{64}', public), 'Missing recipient key')
        packet = remote(SOURCE, source+'ulimit -c 0 && php -d display_errors=0 -d log_errors=0 export.php '+public)
        require(48 < len(packet) <= 16777264, 'Invalid sealed snapshot length')
        digest = hashlib.sha256(packet).hexdigest()
        received = remote(TARGET,target+'php receive.php receive '+work,packet).decode().strip()
        require(received == digest, 'Delivery mismatch')
        # Only paths and a ciphertext digest go into the one-use launcher.
        command = (target + 'sudo /usr/bin/python3 -IB vault.py '+work+' '+digest+' && '+clean
                   +' && echo "PASS temporary transfer key and packet removed"')
        terminal = COMMON+['-tt','aidens@100.95.194.75',command]
        with launcher.open('x') as out:
            out.write('#!/bin/bash\nset -eu\numask 077\n')
            out.write('echo "ApplyWeek • Server 3 • one new encrypted snapshot"\n')
            out.write('echo "Use your Server 3 sudo password, then choose a separate vault passphrase."\n')
            out.write(shlex.join(terminal)+'\n')
        launcher.chmod(0o700)
    except BaseException:
        remote(TARGET, 'for file in '+work+'/private '+work+'/delivery; do if test -f "$file"; then unlink "$file"; fi; done; rmdir '+work)
        raise
    print('PASS sealed Production delivery and transfer digest. Import and comparison pending.')
    print('Run in Mac Terminal:',launcher)


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source_dir')
    parser.add_argument('receiver_dir')
    parser.add_argument('launcher',type=Path)
    a = parser.parse_args()
    try:
        transfer(a.source_dir,a.receiver_dir,a.launcher)
    except (OSError,RuntimeError,subprocess.SubprocessError) as error:
        sys.exit('Transfer stopped. '+(str(error) if isinstance(error,RuntimeError) else 'Review the private SSH connections and staged files.'))
