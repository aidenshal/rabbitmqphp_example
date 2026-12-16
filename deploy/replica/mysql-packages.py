"""Authenticate the MySQL repository, then check each package against its signed index."""
import base64
from email.parser import Parser
import gzip
from hashlib import sha256
from pathlib import Path
import re
import subprocess

# https://dev.mysql.com/doc/refman/8.4/en/checking-gpg-signature.html
FINGERPRINT = 'BCA43417C3B485DD128EC6D4B7B3B788A8D3785C'
HOST = 'https://repo.mysql.com/'
REPO = HOST + 'apt/ubuntu/'
NOBLE = REPO + 'dists/noble/'
INDEX = 'mysql-8.4-lts/binary-amd64/Packages.gz'


def check(ok, reason):
    if not ok:
        raise SystemExit('STOP ' + reason)


def fetch(url, output, size=None, digest=None):
    subprocess.run(['curl', '-q', '-fsSL', '--proto', '=https', '--proto-redir', '=https',
                    '--connect-timeout', '15', '--max-time', '240', '--retry', '2',
                    '--output', str(output), url], check=True)
    if digest:
        check(output.stat().st_size == int(size), 'Unexpected size for ' + output.name)
        with output.open('rb') as file:
            value = sha256()
            for chunk in iter(lambda: file.read(1048576), b''):
                value.update(chunk)
        check(value.hexdigest() == digest, 'Hash mismatch for ' + output.name)


def signed_index():
    # gpgv comes with APT. Use a private keyring and enforce the full primary fingerprint.
    key = Path('key.asc')
    fetch(HOST + 'RPM-GPG-KEY-mysql-2025', key)
    lines = key.read_text('ascii').splitlines()
    check(lines[0] == '-----BEGIN PGP PUBLIC KEY BLOCK-----', 'Unexpected key file')
    body = ''.join(x for x in lines[lines.index('')+1:] if not x.startswith(('=', '-')))
    ring = Path('keys/mysql.gpg').resolve()
    ring.write_bytes(base64.b64decode(body, validate=True))
    fetch(NOBLE + 'InRelease', Path('InRelease'))
    result = subprocess.run(['gpgv', '--keyring', str(ring), '--status-fd', '1',
                             '--output', 'Release', 'InRelease'], check=True,
                            stdout=subprocess.PIPE, text=True)
    valid = [line.split() for line in result.stdout.splitlines() if line.startswith('[GNUPG:] VALIDSIG ')]
    check(len(valid) == 1 and valid[0][-1] == FINGERPRINT, 'Unexpected MySQL signing key')
    check(not re.search(r'\[GNUPG:\] (EXPKEYSIG|EXPSIG|KEYEXPIRED|REVKEYSIG|BADSIG)', result.stdout),
          'Expired or invalid MySQL signature')
    release = Parser().parsestr(Path('Release').read_text())
    check(release['Codename'] == 'noble' and release['Origin'] == 'MySQL', 'Wrong repository')
    entries = [x.split() for x in release['SHA256'].splitlines() if x.strip()]
    matches = [entry for entry in entries if entry[2] == INDEX]
    check(len(matches) == 1, 'Missing or duplicate index')
    digest, size, _ = matches[0]
    path = Path('Packages.gz')
    fetch(NOBLE + INDEX, path, size, digest)
    return [Parser().parsestr(block) for block in gzip.decompress(path.read_bytes()).decode().split('\n\n')]


def main():
    packages = signed_index()
    versions = set()
    for role in ('server-core', 'client-core', 'client', 'client-plugins'):
        name = 'mysql-community-' + role
        rows = [p for p in packages if p['Package'] == name and p['Architecture'] == 'amd64']
        check(len(rows) == 1, 'Check Oracle index for ' + name)
        p = rows[0]
        version = p['Version']
        check(re.fullmatch(r'8\.4\.\d+(?:\.\d+)?-\d+ubuntu24\.04', version), 'Unexpected package version')
        check(int(version.split('-')[0].split('.')[2]) >= 13, 'Receiver must be at least MySQL 8.4.13')
        versions.add(version)
        check(len(versions) == 1, 'Mismatched server and client package versions')
        filename = f'{name}_{version}_amd64.deb'
        check(p['Filename'] == 'pool/mysql-8.4-lts/m/mysql-community/' + filename, 'Unexpected path')
        check(re.fullmatch(r'[a-f0-9]{64}', p['SHA256']), 'Missing package SHA256')
        fetch(REPO + p['Filename'], Path('debs') / filename, p['Size'], p['SHA256'])
        print('Verified', filename, flush=True)


if __name__ == '__main__':
    main()
