"""Ubuntu lab. Bind disposable Apache and two PHP nodes only on loopback."""
import http.client
import os
from pathlib import Path
import socket
import ssl
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ha"))
from web_monitor import Monitor


def reserve():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def stop(process):
    if process.poll() is None:
        process.terminate()
        process.wait(timeout=10)


def run(home):
    processes = []
    ports = [reserve() for _ in range(4)]
    check(len(set(ports)) == 4, "Retry to select distinct ports")
    plain, tls, first, second = ports
    template = ROOT / "deploy/https"
    subprocess.run(["bash", template / "certificate.sh", home / "tls"], check=True,
                   stderr=subprocess.DEVNULL)
    cert = home / "tls/site.crt"
    context = ssl.create_default_context(cafile=str(cert))
    modules = Path('/usr/lib/apache2/modules')
    php = sorted(modules.glob('libphp*.so'))[-1]
    base = f'''ServerRoot "{home}"
ServerName sample.test
PidFile "{home}/server.pid"
ErrorLog "{home}/error.log"
DefaultRuntimeDir "{home}"
Listen 127.0.0.1:{plain}
Listen 127.0.0.1:{tls}
'''
    for name in ['mpm_prefork', 'authz_core', 'dir', 'alias', 'mime', 'ssl', 'rewrite',
                 'proxy', 'proxy_http']:
        base += f'LoadModule {name}_module {modules}/mod_{name}.so\n'
    base += f'''LoadModule php_module {php}
TypesConfig /etc/mime.types
<FilesMatch "\\.php$">
    SetHandler application/x-httpd-php
</FilesMatch>
'''
    site = (template / "applyweek.conf").read_text()
    site = site.replace("*:80>", f"*:{plain}>").replace("*:443>", f"*:{tls}>")
    site = site.replace('/etc/applyweek', str(home)).replace('${APACHE_LOG_DIR}', str(home))
    site = site.replace('/srv/applyweek/prod/published/current/sample', str(ROOT / 'sample'))
    config = home / 'httpd.conf'
    config.write_text(base + site)
    command = ['/usr/sbin/apache2', '-f', str(config)]

    def request(path, secure=True, host='sample.test'):
        port = tls if secure else plain
        # Verify the DNS name in the certificate without changing DNS or /etc/hosts.
        conn = http.client.HTTPConnection(host, port, timeout=4)
        conn.sock = socket.create_connection(('127.0.0.1', port), timeout=4)
        if secure:
            conn.sock = context.wrap_socket(conn.sock, server_hostname=host)
        try:
            conn.request("GET", path)
            res = conn.getresponse()
            return res.status, res.getheader('Location'), res.read()
        finally:
            conn.close()

    def launch(args):
        proc = subprocess.Popen(args, cwd=home, stderr=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
        processes.append(proc)
        return proc

    def apache():
        subprocess.run(command + ['-t'], check=True)
        proc = launch(command + ['-X'])
        for _ in range(50):
            check(proc.poll() is None, 'Apache did not start')
            try:
                request('/login.php', False)
                return proc
            except OSError:
                time.sleep(.1)
        raise RuntimeError("Apache startup timed out")

    def node(name):
        # Read-only router. Never submit a form or contact RabbitMQ.
        router = home / f"{name}.php"
        router.write_text(f"<?php header('X-Lab-Node: {name}'); echo '<!-- {name} -->'; "
                          + "require '" + str(ROOT / 'sample/login.php') + "';")
        return launch(['php', '-S', '127.0.0.1:' + str(nodes[name]), str(router)])

    try:
        gateway = apache()
        for host in ['sample.test', '192.168.64.7', '100.86.240.7']:
            check(request('/login.php', False, host)[:2] == (308, 'https://' + host + '/login.php'),
                  'Redirect to correct HTTPS host')
            check(request('/login.php', True, host)[0] == 200, 'Certificate name ' + host)
        for path in ['/login.php', '/register.php', '/assets/style.css']:
            status, _, body = request(path)
            check(status == 200 and body and b'<?php' not in body, path)
        check(request('/dashboard.php')[0] in (302, 303), 'Dashboard login guard')
        check(request('/planner.php')[0] in (403, 404), 'Private helper')
        check(request('/testRabbitMQ.ini')[0] in (403, 404), 'Private configuration')
        print("PASS trusted lab certificate, HTTP redirect, PHP, styles, access checks")
        stop(gateway)
        nodes = {'one': first, 'two': second}
        active = node('one')
        spare = node('two')
        time.sleep(.5)
        monitor = Monitor(home, nodes)
        check(monitor.poll() == 'one', 'Select primary')
        rules = (ROOT / 'ha/web-routing.conf').read_text().replace('/run/applyweek-route-map', str(home))
        (home / 'web-routing.conf').write_text(rules.replace(':9101/', f':{first}/').replace(':9102/', f':{second}/'))
        gateway = apache()
        check(b'<!-- one -->' in request('/login.php')[2], 'Original node')
        stop(active)
        check(monitor.poll() == 'one', 'One miss should not flip roles')
        time.sleep(1.1)
        check(monitor.poll() == 'two', 'Select standby')
        check(b'<!-- two -->' in request('/login.php')[2], 'Same URL after takeover')
        node('one')
        time.sleep(.5)
        check(Monitor(home, nodes).poll() == 'two', 'No switch on recovery')
        stop(spare)
        monitor.poll()
        time.sleep(1.1)
        check(monitor.poll() == 'one' and b'<!-- one -->' in request('/login.php')[2], 'Reverse takeover')
        stop(processes[-1])
        monitor.poll()
        time.sleep(1.1)
        check(monitor.poll() is None and request('/login.php')[0] == 503, 'Fail closed')
        print("PASS same TLS URL, primary failure, recovery, reverse takeover and both down")
    except Exception:
        if (home / 'error.log').exists():
            print((home / 'error.log').read_text()[-900:], file=sys.stderr)
        raise
    finally:
        for proc in reversed(processes):
            stop(proc)


if __name__ == '__main__':
    check(os.geteuid() != 0, 'Use a regular account')
    with tempfile.TemporaryDirectory(prefix="aw-web-") as tmp:
        run(Path(tmp))
