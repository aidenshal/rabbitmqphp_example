"""Run with a private, socket-only MySQL test instance. No live RabbitMQ traffic."""
from http.cookiejar import CookieJar
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import build_opener, HTTPCookieProcessor, ProxyHandler
from urllib.error import HTTPError
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
DB = 'applyweek_site_test'

# No application DB or RabbitMQ configuration is copied into the lab.
BRIDGE = """<?php
class rabbitMQClient {
    function send_request($message, $throwOnError = false) {
        if (!$throwOnError || file_exists(__DIR__ . '/simulate_timeout')) {
            throw new Exception('Synthetic transport outage');
        }
        require_once __DIR__ . '/testRabbitMQServer.php';
        $conn = new mysqli('localhost', 'root', '', 'applyweek_site_test', 0, getenv('TEST_SOCKET'));
        return dispatchRequest($message, new loginDB($conn));
    }
}
"""


def check(value, message):
    if not value:
        raise RuntimeError(message)


def check_site(work, port, simulate_timeout=True):
    def browser():
        return build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()))

    def page(client, path, form=None, status=200, redirect=None):
        body = urlencode(form).encode() if form else None
        try:
            reply = client.open(f'http://127.0.0.1:{port}/' + path, body, timeout=5)
        except HTTPError as error:
            reply = error
        with reply:
            check(reply.status == status, f'{path} returned HTTP {reply.status}')
            if redirect:
                check(reply.geturl().split('?')[0].endswith(redirect), 'Redirect to ' + redirect)
            return reply.read().decode()

    def token(html, action):
        pattern = 'name="action" value="' + action + '".*?name="csrf" value="([a-f0-9]+)"'
        return re.search(pattern, html, re.S)[1]

    def signup(name, level, term):
        client = browser()
        values = dict(type='register', name=name, username=name, email=name+'@example.invalid',
                      password=secrets.token_hex(12), career_level=level, keywords=term)
        page(client, 'register.php', values, redirect='login.php')
        check('already in use' in page(client, 'register.php', values), 'Duplicate registration')
        login = dict(type='login', username=name, password=values['password'])
        check('Invalid username or password' in page(client, 'login.php', dict(login, password='wrong')),
              'Reject wrong password')
        dashboard = page(client, 'login.php', login, redirect='dashboard.php')
        check(name in dashboard, 'Personal welcome')
        return client, dashboard

    a, first = signup('student_one', 'Entry-Level', 'network')
    b, second = signup('student_two', 'Student', 'design')
    check('Network Technician' in first and 'Design Intern' not in first, 'First shortlist')
    check('Design Intern' in second and 'Network Technician' not in second, 'Second shortlist')
    jobs = page(a, 'jobs.php')
    check('Network Technician' in jobs and 'Design Intern' in jobs, 'Browse populated jobs')
    change = dict(action='set_job_status', job_id='11', status='saved', csrf=token(jobs, 'set_job_status'))
    page(a, 'jobs.php', dict(change, csrf='expired'), status=403)
    page(a, 'jobs.php', change)
    saved = page(a, 'plan.php')
    check('Network Technician' in saved and 'Network Technician' not in page(b, 'plan.php'),
          'Separate plans')
    page(a, 'plan.php', dict(change, status='applied', csrf=token(saved, 'set_job_status')))
    check('Network Technician' in page(a, 'plan.php?view=history'), 'Application history')
    check('Network Technician' not in page(a, 'dashboard.php'), 'Applied listing stays out')
    changed = page(b, 'dashboard.php', dict(action='save_preferences', career_level='Entry-Level',
                   keywords='network', csrf=token(second, 'save_preferences')))
    check('Network Technician' in changed, 'Same listing remains available to another user')
    check('Design Intern' not in changed, 'Edited preferences')
    logout = re.search('action="logout.php".*?name="csrf" value="([a-f0-9]+)"', changed, re.S)[1]
    page(b, 'logout.php', dict(csrf=logout), redirect='login.php')
    for path in ['dashboard.php', 'jobs.php', 'plan.php']:
        page(b, path, redirect='login.php')
    if not simulate_timeout:
        print('PASS HTTP signup, duplicate, login, different shortlists, save, apply, edit and logout')
        return
    (work / 'simulate_timeout').touch()
    for path in ['jobs.php', 'dashboard.php', 'plan.php']:
        check('Synthetic' not in page(a, path, status=503), 'Hide internal error details')
    page(b, 'login.php', dict(type='login', username='test', password='offline'), status=503)
    print('PASS signup, duplicate, login, populated pages, two plans, preferences, actions, logout and outages')


def run(work, sock):
    for path in ['path.inc', 'get_host_info.inc', 'testRabbitMQServer.php', 'login.php.inc',
                 'planner.php.inc', 'logging/events.php']:
        (work / path).parent.mkdir(exist_ok=True)
        shutil.copyfile(ROOT / path, work / path)
    (work / 'sample').mkdir()
    for file in (ROOT / 'sample').glob('*.php'):
        shutil.copyfile(file, work / 'sample' / file.name)
    (work / 'rabbitMQLib.inc').write_text(BRIDGE)
    (work / 'host.ini').touch()
    env = dict(os.environ, TEST_SOCKET=str(sock))
    importer = """require 'rabbitMQLib.inc';
        $client = new rabbitMQClient();
        $job = ['posting_type'=>'External','agency'=>'City'];
        $answer = $client->send_request(['type'=>'import_jobs', 'jobs'=>[
            $job + ['job_id'=>'11','business_title'=>'Network Technician','career_level'=>'Entry-Level'],
            $job + ['job_id'=>'12','business_title'=>'Design Intern','career_level'=>'Student']
        ]], true);
        exit(($answer['processed'] ?? null) === 2 ? 0 : 1);"""
    subprocess.run(['php', '-r', importer], check=True, cwd=work, env=env)
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    server = subprocess.Popen(['php', '-S', '127.0.0.1:' + str(port), '-t', 'sample'],
                              cwd=work, env=env, stderr=subprocess.DEVNULL)
    try:
        time.sleep(.5)
        check(server.poll() is None, 'Local web server did not start')
        check_site(work, port)
    finally:
        if server.poll() is None:
            server.terminate()
            server.wait(timeout=10)


if __name__ == '__main__':
    sock = Path(sys.argv[1]).resolve()
    check(sock.is_socket() and sock.name == 'review.sock' and sock.parent.name.startswith('aw-review.'),
          'Use a dedicated lab socket')
    def sql(statement):
        return subprocess.check_output(['mysql', '--no-defaults', '--protocol=socket',
            '--socket='+str(sock), '--user=root', '--batch', '--skip-column-names'],
            text=True, input=statement).strip()
    check(sql('SELECT @@datadir, @@skip_networking') == str(sock.parent/'data') + '/\t1',
          'Only a private, socket-only server is allowed')
    sql('CREATE DATABASE ' + DB + ' CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci')
    try:
        for script in ['000_accounts.sql', '001_applyweek_jobs.sql', '002_planner.sql']:
            sql('USE ' + DB + ';\n' + (ROOT / 'sql' / script).read_text())
        with tempfile.TemporaryDirectory() as tmp:
            run(Path(tmp), sock)
    finally:
        sql('DROP DATABASE ' + DB)
