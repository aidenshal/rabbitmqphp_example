"""Two independent RabbitMQ nodes, one PHP worker each, only read-only test traffic."""
import json
import os
from pathlib import Path
import secrets
import shutil
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory

from snapshot_lab import accounts, start_broker
from stack_lab import ROOT, check, stop, wait_until


class Router:
    """Return a route for a new request, never retry a previous request."""
    def __init__(self):
        self.active = None
        self.misses = 0

    def choose(self, ready):
        if self.active and ready[self.active]:
            self.misses = 0
            return self.active
        if self.active:
            self.misses += 1
            if self.misses < 2:
                return None  # Pause new traffic until the second observation.
        self.active = next((name for name in ready if ready[name]), None)
        self.misses = 0
        return self.active


def setup(home, port):
    # Import a new, private user, vhost, queue and exchange into this node only.
    key = secrets.token_hex(24)
    vhost = 'pair_lab'
    resource = dict(vhost=vhost, durable=True, auto_delete=False, arguments={})
    definitions = dict(
        vhosts=[dict(name=vhost)],
        users=[dict(name='pair', password_hash=accounts.password_hash(key),
                    hashing_algorithm='rabbit_password_hashing_sha256', tags=[])],
        permissions=[dict(user='pair', vhost=vhost, configure='.*', write='.*', read='.*')],
        exchanges=[dict(name='testExchange', type='topic', internal=False, **resource)],
        queues=[dict(name='testQueue', **resource)])
    (home / 'fixture.json').write_text(json.dumps(definitions))
    (home / 'testRabbitMQ.ini').write_text(f"""[testServer]
BROKER_HOST = 127.0.0.1
BROKER_PORT = {port}
USER = pair
PASSWORD = "{key}"
VHOST = {vhost}
EXCHANGE = testExchange
QUEUE = testQueue
EXCHANGE_TYPE = topic
""")


# Use the project's actual request, generated reply queue and correlation logic.
# A unique challenge keeps a stale answer from passing as a fresh health check.
WORKER = """
require 'rabbitMQLib.inc';
$name = $argv[1];
$server = new rabbitMQServer('testRabbitMQ.ini', 'testServer');
$server->process_requests(function ($request) use ($name) {
    if (!in_array($request['type'] ?? '', ['probe', 'read'], true)) {
        return ['ok' => false];
    }
    return ['ok' => true, 'node' => $name, 'id' => $request['id']];
});
"""
CLIENT = """
require 'rabbitMQLib.inc';
$client = new rabbitMQClient('testRabbitMQ.ini', 'testServer');
$id = bin2hex(random_bytes(16));
$answer = $client->send_request(['type' => $argv[1], 'id' => $id], true);
if (($answer['ok'] ?? false) !== true || ($answer['id'] ?? '') !== $id) exit(1);
echo $answer['node'];
"""


def call(home, operation):
    try:
        reply = subprocess.run(['php', '-r', CLIENT, operation], cwd=home, timeout=4,
                               env={'HOME': str(home), 'PATH': '/usr/bin:/bin'},
                               capture_output=True, text=True)
        return reply.stdout if reply.returncode == 0 else None
    except subprocess.TimeoutExpired:
        return None


def exercise(home, log, processes):
    nodes = {}
    router = Router()

    def start(name):
        # Rejoining uses a fresh node for the same role, with no old messages.
        directory = home / (name + '-' + secrets.token_hex(4))
        directory.mkdir()
        (directory / 'host.ini').touch()
        for file in ('rabbitMQLib.inc', 'get_host_info.inc'):
            shutil.copyfile(ROOT / file, directory / file)
        group = []
        processes.append(group)
        start_broker(directory, group, log, setup)
        worker = subprocess.Popen(['php', '-r', WORKER, name], cwd=directory,
                                  env={'HOME': str(directory), 'PATH': '/usr/bin:/bin'},
                                  stdout=log, stderr=log, start_new_session=True)
        group.append(worker)
        wait_until(worker, lambda: call(directory, 'probe') == name, 'Private PHP worker')
        nodes[name] = (directory, group)

    def lose(name):
        for process in reversed(nodes[name][1]):
            stop(process)

    def poll(expected, selected):
        # The routing decision gets only the probe results, never the failure script.
        ready = {name: call(folder, 'probe') == name for name, (folder, _) in nodes.items()}
        route = router.choose(ready)
        check((route, router.active) == (expected, selected), 'Unexpected broker choice')
        if route:
            check(call(nodes[route][0], 'read') == route, 'No matching reply from the chosen worker')
        print('Healthy', [name for name in ready if ready[name]], 'new reads', route or 'paused', flush=True)

    start('one')
    start('two')
    poll('one', 'one')
    lose('one')
    poll(None, 'one')
    poll('two', 'two')
    print('PASS first outage, two misses, new request answered by two')
    start('one')
    poll('two', 'two')
    lose('two')
    poll(None, 'two')
    poll('one', 'one')
    print('PASS recovered partner stayed on standby, then answered after reverse takeover')
    lose('one')
    poll(None, 'one')
    poll(None, None)
    print('PASS neither broker available, new requests stopped')


if __name__ == '__main__':
    check(os.geteuid() != 0 and sys.argv[1:] == ['--run'], 'Use a regular account and --run')
    os.umask(0o077)

    def shutdown(*_):
        raise SystemExit(1)

    for sig in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, shutdown)
    with TemporaryDirectory(prefix='aw-broker-pair-', dir='/tmp') as tmp:
        groups = []
        with (Path(tmp) / 'lab.log').open('wb') as log:
            try:
                exercise(Path(tmp), log, groups)
            finally:
                for group in reversed(groups):
                    for process in reversed(group):
                        stop(process)
    print('PASS lab stopped and temporary data removed')
