"""Extract one pinned Ubuntu binary. Do not install or activate the default daemon."""
from pathlib import Path
import hashlib
import os
import platform
import stat
import subprocess
import sys
import tempfile

PACKAGES = {
    'aarch64': 'dc04cf2a453b57c08343f6b6e69606b4daa595e4c5745337f9de3d423bb1755b',
    'x86_64': '2fc7bd5728fd98c7beb25cdb852330b5fed3c567be5da1bb8ffc2a6a97d97e85'
}
DEST = Path('/opt/applyweek-gateway/usr/sbin/haproxy')


def check(ok, msg):
    if not ok:
        raise SystemExit('STOP '+msg)


def main():
    check(os.getuid()==0 and len(sys.argv)==2, 'Use sudo with the reviewed Ubuntu HAProxy package')
    os.umask(0o077)
    with os.fdopen(os.open(sys.argv[1],os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'rb') as f:
        check(stat.S_ISREG(os.fstat(f.fileno()).st_mode), 'Expected a package file')
        data = f.read(10*1024*1024)
    check(hashlib.sha256(data).hexdigest()==PACKAGES.get(platform.machine()), 'Unexpected package hash')
    with tempfile.TemporaryDirectory(dir='/opt') as stage:
        root=Path(stage)
        package=root/'haproxy.deb'
        package.write_bytes(data)
        subprocess.run(['/usr/bin/dpkg-deb','-x',package,root/'payload'],check=True)
        binary=(root/'payload/usr/sbin/haproxy').read_bytes()
    for directory in reversed(DEST.parents):
        if not os.path.lexists(directory):
            directory.mkdir()
            directory.chmod(0o755)
        info=directory.lstat()
        check(stat.S_ISDIR(info.st_mode) and info.st_uid==0 and not info.st_mode&0o022, 'Check install path')
    if not os.path.lexists(DEST):
        with DEST.open('xb') as f:
            f.write(binary)
            os.fchmod(f.fileno(),0o755)
    info=DEST.lstat()
    check(stat.S_ISREG(info.st_mode) and info.st_uid==0 and stat.S_IMODE(info.st_mode)==0o755
          and DEST.read_bytes()==binary, 'Existing binary differs')
    output=subprocess.check_output([DEST,'-vv'],text=True,env={'PATH':'/usr/bin:/bin'})
    check('3.2.25' in output and '+OPENSSL' in output and '+LUA' in output, 'Check HAProxy features')
    print('PASS private HAProxy binary, OpenSSL and Lua. Default package services untouched.')


if __name__=='__main__':
    main()
