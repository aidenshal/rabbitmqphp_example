"""Output a public configuration only. No installation, advertisement or route changes."""
import ipaddress
from pathlib import Path
import re
import socket
import sys

TEMPLATE = Path(__file__).with_name('haproxy.cfg.in')
S4 = {
    'S4_LUA': '    tune.lua.bool-sample-conversion normal\n    lua-load /etc/applyweek-gateway/route.lua',
    'S4_GATE': '''    http-request set-var(txn.route) lua.applyweek_route
    http-request deny deny_status 503 unless { var(txn.route) -m str original local }''',
    'S4_SELECT': '    use_backend local_origin if { var(txn.route) -m str local }',
    'S4_ORIGIN': '''
backend local_origin
    http-request set-header Host localhost
    option httpchk
    http-check send meth GET uri /login.php ver HTTP/1.1 hdr Host localhost
    http-check expect status 200
    server s4 127.0.0.1:9443 ssl sni str(localhost) verify required verifyhost localhost ca-file /etc/applyweek-gateway/standby.crt check check-sni localhost inter 5s fall 1 rise 2'''
}


def render(host, dns, vip):
    if host not in ('it490server', 'it490server4'):
        raise ValueError('unexpected host')
    if not re.fullmatch(r'applyweek\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.ts\.net', dns):
        raise ValueError('expected full Service DNS name')
    if ipaddress.IPv4Address(vip) not in ipaddress.IPv4Network('100.64.0.0/10') or vip in {
        '100.86.240.7', '100.103.127.97', '100.95.194.75', '100.86.153.21'
    }:
        raise ValueError('expected the separate Service IPv4 TailVIP')
    text = TEMPLATE.read_text().replace('@DNS@', dns).replace('@VIP@', vip)
    for key, block in S4.items():
        text = text.replace('@'+key+'@', block if host == 'it490server4' else '')
    return text


if __name__ == '__main__':
    if len(sys.argv) != 3:
        sys.exit('Pass the Service FQDN and IPv4 TailVIP from the Tailscale admin console')
    try:
        print(render(socket.gethostname(), *sys.argv[1:]), end='')
    except ValueError as e:
        sys.exit('HOLD '+str(e))
