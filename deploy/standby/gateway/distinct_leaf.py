"""One-time correction for the original, unadvertised Server 4 gateway certificate."""
import importlib.util
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

spec=importlib.util.spec_from_file_location('gateway',Path(__file__).with_name('install.py'))
gw=importlib.util.module_from_spec(spec)
spec.loader.exec_module(gw)
OTHER='30c79db5f7df9b75565acb574e5fd0fe975e4fc038f24f8d0458f70a8594d65d'
ORIGINAL='1940a2427e01113b8d2008ba482dabb3475c2cbed24753395eb49fb4feb95d41'


def check_pair(folder,first,second):
    both = folder/'pair.pem'
    gw.put(both,first+second,0o600)
    for i,cert in enumerate((first,second)):
        leaf=folder/('leaf'+str(i)+'.crt')
        gw.put(leaf,cert,0o600)
        gw.run('openssl','verify','-purpose','sslserver','-verify_ip',gw.VIP,'-CAfile',both,leaf)


def refresh(dns,first):
    gw.require(os.geteuid()==0 and socket.gethostname()=='it490server4','Use sudo on Server 4 only')
    gw.renderer.render(socket.gethostname(),dns,gw.VIP)
    gw.require('svc:applyweek' not in gw.run('tailscale','serve','status','--json')
               and not os.path.lexists('/run/applyweek-gateway-route'),
               'Stop. Review existing route and advertisement.')
    for name in ('service.pem','service.crt'):
        gw.root_path(gw.ETC/name)
    gw.check_leaf(gw.ETC/'service.crt',dns,gw.VIP)
    old=gw.certificate(gw.ETC/'service.crt',ORIGINAL)
    first=gw.certificate(first,OTHER)
    gw.require((gw.ETC/'service.pem').read_bytes().startswith(old),'Unexpected key pair')
    gw.status(dns)
    with tempfile.TemporaryDirectory(dir=gw.ETC) as tmp:
        folder=Path(tmp)
        gw.identity(dns,folder)
        check_pair(folder,first,gw.certificate(folder/'service.crt'))
        names=['service.pem','service.crt']
        for name in names:
            os.link(gw.ETC/name,folder/('old-'+name))
        try:
            for name in names:
                os.replace(folder/name,gw.ETC/name)
            gw.run('systemctl','restart',gw.SERVICE)
            for attempt in range(8):
                time.sleep(2)
                try:
                    gw.status(dns)
                    break
                except (RuntimeError,OSError):
                    if attempt==7:
                        raise
        except BaseException:
            for name in names:
                os.replace(folder/('old-'+name),gw.ETC/name)
            gw.run('systemctl','restart',gw.SERVICE)
            raise
    print('PASS distinct Server 4 leaf. Both service certificates verified in the same file.')


if __name__=='__main__':
    os.umask(0o077)
    try:
        refresh(sys.argv[1],Path(sys.argv[2]))
    except RuntimeError as error:
        sys.exit('HOLD '+str(error))
    except Exception as error:
        sys.exit('HOLD '+type(error).__name__+' during the private gateway certificate check.')
