"""Create local secrets once. Only salted RabbitMQ hashes travel to the broker."""
from pathlib import Path
import base64
import configparser
import hashlib
import json
import os
import secrets
import socket
import sys

NODES = {'it490server': 'web', 'it490server2': 'worker', 'it490server3': 'source',
         'it490server4': 'collector'}
ENVS = {'dev': 'applyweek_dev', 'qa': 'applyweek_qa', 'prod': 'testhost'}
ROOT = Path.home() / '.config/applyweek'


def password_hash(password):
    salt = secrets.token_bytes(4)
    return base64.b64encode(salt + hashlib.sha256(salt + password.encode()).digest()).decode()


def account(name, file, vhost=None):
    if not file.exists():
        with file.open('x') as out:
            pw = secrets.token_hex(32)
            if vhost:
                out.write('[testServer]\nBROKER_HOST = 100.95.194.75\nBROKER_PORT = 5672\n'
                          f'USER = {name}\nPASSWORD = "{pw}"\nVHOST = {vhost}\n'
                          'EXCHANGE = testExchange\nQUEUE = testQueue\nEXCHANGE_TYPE = topic\n')
            else:
                out.write(pw + '\n')
    if file.is_symlink() or file.stat().st_mode & 0o077 or file.stat().st_uid != os.getuid():
        raise ValueError('Check permissions on ' + str(file))
    if vhost:
        config = configparser.ConfigParser(interpolation=None)
        config.read(file)
        section = config['testServer']
        if section['USER'] != name or section['VHOST'] != vhost:
            raise ValueError('A different collector is configured. No change made.')
        pw = section['PASSWORD'].strip('"')
    else:
        pw = file.read_text().strip()
    if len(pw) != 64 or not all(c in '0123456789abcdef' for c in pw):
        raise ValueError('Review existing secret format')
    return password_hash(pw)


def create(role):
    ROOT.mkdir(mode=0o700, exist_ok=True, parents=True)
    result = {'aw_copy_' + role: account('aw_copy_' + role, ROOT/'snapshot.password')}
    if role == 'collector':
        for env in ('dev', 'qa'):
            name = 'aw_import_' + env
            result[name] = account(name, ROOT/f'collector-{env}.ini', ENVS[env])
    # Redirect into a private file on Server 3. Never send plain passwords.
    return result


if __name__ == '__main__':
    os.umask(0o077)
    if os.geteuid() == 0 or sys.stdout.isatty():
        sys.exit('Run as the service owner with output piped to the broker staging directory.')
    print(json.dumps(create(NODES[socket.gethostname().split('.')[0]])))
