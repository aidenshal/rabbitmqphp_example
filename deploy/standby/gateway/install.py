"""Stage only a loopback TLS listener. Never advertise, switch origins or authorize a writer."""
import hashlib
import importlib.util
import os
from pathlib import Path
import resource
import socket
import ssl
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

HERE = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('gateway_render', HERE/'render.py')
renderer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(renderer)
ETC = Path('/etc/applyweek-gateway')
BINARY = Path('/opt/applyweek-gateway/usr/sbin/haproxy')
UNITS = Path('/etc/systemd/system')
SERVICE = 'applyweek-gateway.service'
CHECK = 'applyweek-gateway-check'
VIP = '100.119.222.239'
S1 = 'bc385f9704678b0b23c33360afc672b7c9833f24fe199e2f0ecfc57ade6d4b40'
LOCAL = Path('/etc/applyweek-standby/web/site.crt')
ENV = {'PATH': '/usr/sbin:/usr/bin:/sbin:/bin', 'LC_ALL': 'C'}


def require(value, message):
    if not value:
        raise RuntimeError(message)


def run(*args, data=None, credentials=False):
    env = dict(ENV)
    if credentials:
        env['CREDENTIALS_DIRECTORY'] = str(ETC)
    p = subprocess.run(args, input=data or b'', env=env, capture_output=True, cwd='/', timeout=50)
    if p.returncode and credentials:
        # Only show HAProxy parser errors, never secret source bytes.
        for line in p.stderr.decode(errors='replace').splitlines():
            if 'parsing [' in line:
                print(line[:350], file=sys.stderr)
    require(p.returncode == 0, 'Check '+str(args[0])+' and the gateway journal.')
    return p.stdout.decode().strip()


def root_path(path, directory=False):
    info = path.lstat()
    require((stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))
            and info.st_uid == 0 and not info.st_mode & 0o022,
            'Expected a protected root-owned path at '+str(path))


def put(path, data, mode=0o644):
    if not os.path.lexists(path):
        with path.open('xb') as f:
            f.write(data)
            f.flush()
            os.fchmod(f.fileno(), mode)
    root_path(path)
    require(stat.S_IMODE(path.stat().st_mode) == mode and data == path.read_bytes(),
            'Keep existing file for review: '+str(path))


def certificate(path, expected=None):
    # Canonicalize a single public leaf. Do not include any appended trust roots or keys.
    data = path.read_text().strip()
    require(data.startswith('-----BEGIN CERTIFICATE-----') and data.endswith('-----END CERTIFICATE-----')
            and data.count('-----BEGIN') == 1, 'Expected one public certificate')
    der = ssl.PEM_cert_to_DER_cert(data)
    require(expected is None or hashlib.sha256(der).hexdigest() == expected, 'Server 1 fingerprint mismatch')
    return ssl.DER_cert_to_PEM_cert(der).encode()


def check_leaf(path, dns, ip):
    run('openssl', 'x509', '-in', path, '-noout', '-checkend', '86400')
    for flag, name in (('-verify_hostname', dns), ('-verify_ip', ip)):
        run('openssl', 'verify', '-purpose', 'sslserver', '-CAfile', path, flag, name, path)


def identity(dns, directory=ETC):
    leaf, pem = directory/'service.crt', directory/'service.pem'
    if not os.path.lexists(leaf) and not os.path.lexists(pem):
        with TemporaryDirectory(dir=ETC) as tmp:
            key, public = Path(tmp)/'key', Path(tmp)/'leaf'
            # OpenSSL chooses a self-signed issuer by subject. Both hosts have the
            # same DNS and IP SANs, so give each leaf a distinct issuer name.
            subject = '/CN=applyweek/OU='+socket.gethostname()
            run('openssl', 'req', '-x509', '-newkey', 'rsa:3072', '-nodes', '-sha256', '-days', '90',
                '-config', '/dev/stdin', '-subj', subject,
                '-addext', 'subjectAltName=DNS:'+dns+',IP:'+VIP,
                '-addext', 'basicConstraints=critical,CA:FALSE', '-addext', 'extendedKeyUsage=serverAuth',
                '-keyout', key, '-out', public, data=b'[req]\ndistinguished_name=dn\n[dn]\n')
            put(pem, certificate(public)+key.read_bytes(), 0o600)
            put(leaf, certificate(public))
    root_path(leaf)
    root_path(pem)
    require(stat.S_IMODE(pem.stat().st_mode) == 0o600 and pem.read_bytes().startswith(certificate(leaf)),
            'Review the service certificate and private key')
    check_leaf(leaf, dns, VIP)


def status(dns):
    run('systemctl', 'is-active', '--quiet', SERVICE)
    lines = run('ss', '-ltnH', 'sport = :9444').splitlines()
    require(len(lines) == 1 and lines[0].split()[3] == '127.0.0.1:9444', 'Expected loopback listener only')
    leaf = ETC/'service.crt'
    for name in [dns, VIP]:
        ctx = ssl.create_default_context(cafile=leaf)
        with socket.create_connection(('127.0.0.1', 9444), timeout=8) as conn:
            with ctx.wrap_socket(conn, server_hostname=name) as tls:
                require(ssl.DER_cert_to_PEM_cert(tls.getpeercert(True)).encode() == certificate(leaf),
                        'Unexpected loopback certificate')
                tls.sendall(('GET /login.php HTTP/1.1\r\nHost: '+name+'\r\nConnection: close\r\n\r\n').encode())
                response = tls.makefile('rb').read(65536)
                require(response.startswith(b'HTTP/1.1 200 ') and b'<form action="login.php"' in response,
                        'Check primary TLS and login response')
    print('PASS loopback 127.0.0.1:9444, service DNS and IPv4 certificate, login form.')
    print(run('openssl', 'x509', '-in', leaf, '-noout', '-fingerprint', '-sha256', '-enddate'))


def stage(host, source, dns):
    config = renderer.render(host, dns, VIP)
    require(os.geteuid() == 0 and source.is_absolute(), 'Use sudo and an absolute S1 public certificate path')
    require(not any(os.path.lexists('/run/applyweek-gateway-'+suffix) for suffix in ('route','ready')),
            'Review existing route state before staging')
    for parent in BINARY.parents:
        root_path(parent, True)
    root_path(BINARY)
    version = run(BINARY, '-vv')
    require('HAProxy version 3.' in version and 'OpenSSL' in version and 'Lua' in version,
            'Expected HAProxy 3 with OpenSSL and Lua')
    if not os.path.lexists(ETC):
        ETC.mkdir()
        ETC.chmod(0o755)
    root_path(ETC, True)
    primary = ETC/'primary.crt'
    put(primary, certificate(source, S1))
    check_leaf(primary, 'sample.test', '100.86.240.7')
    if host == 'it490server4':
        root_path(LOCAL)
        put(ETC/'standby.crt', certificate(LOCAL))
        check_leaf(ETC/'standby.crt', 'localhost', '127.0.0.1')
        for name in ('route.lua', 'health.py'):
            put(ETC/name, (HERE/name).read_bytes())
        for name in (CHECK+'.service', CHECK+'.timer'):
            put(UNITS/name, (HERE/name).read_bytes())
    identity(dns)
    # Validate syntax before publishing the new configuration or starting any unit.
    with TemporaryDirectory(dir=ETC) as tmp:
        candidate = Path(tmp)/'candidate.cfg'
        candidate.write_text(config)
        run(BINARY, '-c', '-f', candidate, credentials=True)
    put(ETC/'haproxy.cfg', config.encode())
    put(UNITS/SERVICE, (HERE/SERVICE).read_bytes())
    run('systemctl', 'daemon-reload')
    run('systemctl', 'enable', '--now', SERVICE)
    # No readiness timer or Tailscale advertisement is started during staging.
    for attempt in range(7):
        try:
            status(dns)
            return
        except (OSError, RuntimeError):
            if attempt == 6:
                raise
            time.sleep(2)


def main(args):
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    host = socket.gethostname()
    if len(args) == 3 and args[0] == 'stage':
        stage(host, Path(args[1]), args[2])
    elif len(args) == 2 and args[0] == 'status':
        renderer.render(host, args[1], VIP)
        status(args[1])
    else:
        sys.exit('Use stage PRIMARY_PUBLIC_CERT SERVICE_DNS or status SERVICE_DNS')


if __name__ == '__main__':
    try:
        main(sys.argv[1:])
    except RuntimeError as error:
        sys.exit('HOLD '+str(error))
    except Exception as error:
        sys.exit('HOLD check gateway files, dependencies and TLS. '+type(error).__name__)
