"""Stage signed RabbitMQ binaries without replacing Ubuntu's existing broker."""
import gzip
import hashlib
import os
from pathlib import Path
import platform
import re
import shutil
import socket
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

VERSION='4.2.9'
FINGERPRINT='0A9AF2115F4687BD29803A206B73A36E6026DFCA'
SHA='974df01a83a5c26843925827981603e2f955ba7f38236a7b3f9142e182ad8083'
BASE='https://deb1.rabbitmq.com/rabbitmq-erlang/ubuntu/noble/'
OTP='1:27.3.4.6-1'
PACKAGES='base asn1 crypto eldap inets mnesia os-mon parsetools public-key runtime-tools ssl syntax-tools tools xmerl'.split()
OUT=Path('/opt/applyweek-mq')
HOST=socket.gethostname()

def check(ok,reason):
    if not ok:
        raise RuntimeError(reason)

def run(*args,**kw):
    return subprocess.check_output(args,**kw)

def verify(path,sha):
    check(hashlib.sha256(Path(path).read_bytes()).hexdigest()==sha,'Checksum mismatch for '+str(path))

def signed(*files):
    result=run('gpgv','--status-fd','1','--keyring',str(Path('key.gpg').resolve()),*files)
    check(b'[GNUPG:] VALIDSIG '+FINGERPRINT.encode()+b' ' in result,'Unexpected signing key')

def download(url,path):
    if not Path(path).exists():
        run('curl','-fsSL','--proto','=https','--proto-redir','=https','--retry','2',
            '--max-time','120','-o',path+'.part',url)
        os.replace(path+'.part',path)

def manifest():
    signed('InRelease')
    sha=re.findall(r'(?m)^\s*([a-f0-9]{64})\s+\d+ main/binary-amd64/Packages.gz$',Path('InRelease').read_text())
    check(len(sha)==1,'Package index metadata missing')
    verify('Packages.gz',sha[0])
    packages={}
    for item in gzip.decompress(Path('Packages.gz').read_bytes()).decode().split('\n\n'):
        data=dict(line.split(': ',1) for line in item.splitlines() if ': ' in line and not line.startswith(' '))
        name=data.get('Package','')
        if data.get('Version')!=OTP or name not in ['erlang-'+p for p in PACKAGES]:
            continue
        file=data['Filename']
        check(data['Architecture']=='amd64' and file==f'pool/main/e/erlang/{name}_27.3.4.6-1_amd64.deb','Unexpected package')
        packages[name]=(file,data['SHA256'])
    check(len(packages)==len(PACKAGES),'Incomplete Erlang package set')
    return list(packages.values())

def fetch():
    check(os.geteuid()!=0,'Fetch as the ordinary operator')
    os.umask(0o077)
    download('https://github.com/rabbitmq/signing-keys/releases/download/3.0/rabbitmq-release-signing-key.asc','rabbitmq.asc')
    if not Path('key.gpg').exists():
        Path('key.gpg').write_bytes(run('gpg','--dearmor',input=Path('rabbitmq.asc').read_bytes()))
    url=f'https://github.com/rabbitmq/rabbitmq-server/releases/download/v{VERSION}/rabbitmq-server-generic-unix-{VERSION}.tar.xz'
    for ext in ['.asc','']:
        download(url+ext,'rabbit.tar.xz'+ext)
    verify('rabbit.tar.xz',SHA)
    signed('rabbit.tar.xz.asc','rabbit.tar.xz')
    if HOST!='it490server':
        download(BASE+'dists/noble/InRelease','InRelease')
        download(BASE+'dists/noble/main/binary-amd64/Packages.gz','Packages.gz')
        def take(pair):
            file,sha=pair
            out=Path(file).name
            download(BASE+file,out)
            verify(out,sha)
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(take,manifest()))
    print('PASS signed RabbitMQ and compatible Erlang runtime verified on',HOST)

def relocate(directory):
    # The Debian wrapper hardcodes ROOTDIR even when ERL_ROOTDIR is supplied.
    check(HOST in ('it490server3','it490server4') and not directory.is_symlink(),'Private OTP only')
    for relative in ['bin/erl','erts-15.2.7.4/bin/erl']:
        wrapper=directory/relative
        check(wrapper.resolve()==wrapper.absolute() and wrapper.stat().st_uid==0,'Check private OTP launcher')
        original=wrapper.read_text()
        updated=original.replace('ROOTDIR=/usr/lib/erlang','ROOTDIR=/opt/applyweek-mq/erlang')
        check('ROOTDIR=/opt/applyweek-mq/erlang' in updated,'Unexpected OTP launcher')
        if original!=updated:
            with tempfile.NamedTemporaryFile(dir=wrapper.parent, mode='w', delete=False) as f:
                f.write(updated)
                os.fchmod(f.fileno(),0o755)
            os.replace(f.name,wrapper)


def install():
    check(os.geteuid()==0 and HOST in ('it490server','it490server3','it490server4'),'Unexpected host')
    if OUT.exists() and HOST!='it490server':
        check(not OUT.is_symlink() and OUT.stat().st_uid==0,'Existing runtime, review before replacing')
        relocate(OUT/'erlang')
        print('PASS checked private OTP launchers')
        return
    check(not os.path.lexists(OUT),'Existing runtime, review before replacing')
    os.umask(0o022)
    # Recheck private copies. Never unpack a user-writable archive with privileges.
    source=Path.cwd()
    with tempfile.TemporaryDirectory(dir='/opt') as scratch:
        os.chdir(scratch)
        for file in ['rabbit.tar.xz','rabbit.tar.xz.asc','key.gpg','InRelease','Packages.gz']:
            if (source/file).is_file():
                shutil.copyfile(source/file,file)
        verify('rabbit.tar.xz',SHA)
        signed('rabbit.tar.xz.asc','rabbit.tar.xz')
        dest=Path('runtime')
        (dest/'rabbit').mkdir(parents=True)
        run('tar','--no-same-owner','--no-same-permissions','-xJf','rabbit.tar.xz','-C',dest/'rabbit','--strip-components=1')
        if HOST=='it490server':
            (dest/'erlang').symlink_to('/usr/lib/erlang')
        else:
            check(platform.machine()=='x86_64','Unexpected receiver architecture')
            for file,sha in manifest():
                name=Path(file).name
                shutil.copyfile(source/name,name)
                verify(name,sha)
                run('dpkg-deb','-x',name,'otp')
            shutil.move('otp/usr/lib/erlang',dest/'erlang')
            relocate(dest/'erlang')
        check((dest/'erlang/releases/27/OTP_VERSION').read_text().strip().startswith('27.3.4.6'),'Unexpected OTP version')
        check((dest/'rabbit/sbin/rabbitmq-server').is_file(),'Missing server')
        dest.rename(OUT)
    print('PASS private broker runtime staged. Existing system packages unchanged.')

if __name__=='__main__':
    if sys.argv[1:]==['fetch']:
        fetch()
    elif sys.argv[1:]==['install']:
        install()
    else:
        sys.exit('Use fetch or install.')
