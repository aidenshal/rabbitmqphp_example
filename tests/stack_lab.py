"""Private Ubuntu stack. --run uses fixtures, --city fetches NYC Open Data twice."""
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

import live_smoke
from site_test import ROOT, check, check_site

BROKER = "/usr/lib/rabbitmq/bin/rabbitmq-server"


def port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def wait_until(process, ready, name):
    for _ in range(150):
        check(process.poll() is None, name + " exited early")
        if ready():
            return
        time.sleep(.2)
    raise RuntimeError(name + " startup timed out")


def accepts(number):
    try:
        with socket.create_connection(("127.0.0.1", number), timeout=.5):
            return True
    except OSError:
        return False


def city_checks(home, web, webserver, client, execute):
    # Use the real HTTPS collector twice, with only the private lab QA settings.
    original = {}
    for batch in (1, 2):
        result = execute(["php", "datasource/collect_jobs.php", "--qa"], deadline=60)
        lines = result.splitlines()
        check(lines and lines[0] == "Collector target: qa", "Expected the lab QA collector")
        saved = re.fullmatch(r"Saved/updated ([0-9]+) postings\.", lines[-1])
        check(saved and int(saved[1]) > 0, "Expected a confirmed city import")
        rows = execute(client, "SELECT job_id, first_collected_at, collected_at FROM lab.applyweek_jobs")
        entries = [line.split("\t") for line in rows.splitlines()]
        arrivals = {job: first for job, first, last in entries}
        check(len(arrivals) == len(entries) and 'NULL' not in arrivals.values(),
              "Expected distinct jobs with arrival times")
        print(f"PASS NYC import {batch} confirmed {saved[1]} jobs, {len(entries)} distinct rows")
        if batch == 1:
            check(len(entries) == int(saved[1]), "First import row count")
            original = arrivals
            time.sleep(1.1)  # MySQL timestamps are only precise to the second.
        else:
            check(original.items() <= arrivals.items(), "First collection times changed")
            refreshed = sum(first < last for job, first, last in entries)
            check(refreshed > 0 and refreshed + len(entries) - len(original) == int(saved[1]),
                  "Expected repeated jobs to refresh without creating extra rows")
            print(f"PASS {refreshed} repeat jobs kept their first arrival time")

    # Only this test process can submit to the random port it just opened.
    origin = f"http://127.0.0.1:{web}"

    class LabBrowser(live_smoke.Browser):
        def can_submit(self):
            return (self.url == origin and webserver.poll() is None
                    and Path(f"/proc/{webserver.pid}/cwd").resolve(strict=True) == home)

    live_smoke.check_accounts([LabBrowser(origin), LabBrowser(origin)],
                              ["lab_student_one", "lab_student_two"], print)


def exercise(home, processes, output, city=False, demo=False):
    env = {"PATH": "/usr/sbin:/usr/bin:/bin", "HOME": str(home), "LANG": "C.UTF-8",
           "MYSQL_TEST_LOGIN_FILE": str(home / "unused")}
    web, broker, epmd, dist = [port() for _ in range(4)]
    if demo:
        web = 8091
        check(not accepts(web), "Another preview already uses 8091")
    check(len({web, broker, epmd, dist}) == 4, "Retry to reserve separate ports")

    def start(args):
        proc = subprocess.Popen(args, cwd=home, env=env, start_new_session=True,
                                stdout=output, stderr=output)
        processes.append(proc)
        return proc

    def execute(args, stdin="", deadline=40):
        reply = subprocess.run(args, input=stdin, cwd=home, env=env, text=True,
                               stdout=subprocess.PIPE, stderr=output, timeout=deadline)
        check(reply.returncode == 0, "Failed lab step " + args[0])
        return reply.stdout.strip()

    for path in ("get_host_info.inc", "path.inc", "login.php.inc", "planner.php.inc",
                 "rabbitMQLib.inc", "testRabbitMQServer.php", "logging/events.php",
                 "datasource/collect_jobs.php", "datasource/collector_config.php"):
        (home / path).parent.mkdir(exist_ok=True)
        shutil.copyfile(ROOT / path, home / path)
    (home / "host.ini").touch()
    (home / "sample").mkdir()
    for page in (ROOT / "sample").glob("*.php"):
        shutil.copyfile(page, home / "sample" / page.name)

    if demo:
        shutil.copytree(ROOT / "sample/assets", home / "sample/assets")
        # Use a unique cookie name so this site can't overwrite a Dev or QA session.
        for page in (home / "sample").glob("*.php"):
            page.write_text(page.read_text().replace("IT490_SESSION", "AW_DEMO_SESSION"))

    # New data directory, socket in a 0700 directory, no TCP listener.
    sock = home / "lab.sock"
    data = home / "data"
    data.mkdir()
    server = ["/usr/sbin/mysqld", "--no-defaults", f"--datadir={data}", f"--socket={sock}",
              f"--pid-file={home}/my.pid", "--skip-networking", "--mysqlx=OFF",
              "--performance-schema=OFF", "--innodb-buffer-pool-size=32M",
              "--skip-log-bin", "--secure-file-priv=NULL"]
    execute(server + ["--initialize-insecure"], deadline=90)
    db = start(server)
    wait_until(db, sock.is_socket, "MySQL")
    client = ["mysql", "--no-defaults", "--protocol=socket", "--socket="+str(sock),
              "--user=root", "--batch", "--skip-column-names"]
    check(execute(client, "SELECT @@datadir,@@skip_networking") == str(data) + "/\t1",
          "Expected a fresh private instance")
    pw = secrets.token_hex(24)
    schema = ''.join((ROOT / "sql" / file).read_text() + "\n" for file in
                     ["000_accounts.sql", "001_applyweek_jobs.sql", "002_planner.sql"])
    execute(client, "CREATE DATABASE lab CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci; USE lab;\n"
            + schema + f"CREATE USER 'student'@'localhost' IDENTIFIED BY '{pw}';"
            + "GRANT SELECT, INSERT, UPDATE, DELETE ON lab.* TO 'student'@'localhost';")
    private = home / "config/private"
    private.mkdir(parents=True)
    (private / "database.ini").write_text(f"user=student\npassword={pw}\ndatabase=lab\nsocket={sock}\n")

    # This node has its own distribution port, cookie, schema, log, and process group.
    (home / "plugins").write_text("[].\n")
    (home / "isolated.env").touch()
    key = secrets.token_hex(24)
    (home / "rabbitmq.conf").write_text(f"""listeners.tcp.1 = 127.0.0.1:{broker}
distribution.listener.interface = 127.0.0.1
default_user = labuser
default_pass = {key}
default_vhost = applyweek_qa
disk_free_limit.absolute = 100MB
""")
    env.update(ERL_EPMD_PORT=str(epmd), ERL_EPMD_ADDRESS="127.0.0.1",
               RABBITMQ_NODENAME="awtest"+secrets.token_hex(4)+"@localhost",
               RABBITMQ_DIST_PORT=str(dist), RABBITMQ_NODE_PORT=str(broker),
               RABBITMQ_NODE_IP_ADDRESS="127.0.0.1", RABBITMQ_SERVER_ADDITIONAL_ERL_ARGS="+S 2:2",
               RABBITMQ_CONF_ENV_FILE=str(home/"isolated.env"),
               RABBITMQ_CONFIG_FILE=str(home/"rabbitmq.conf"),
               RABBITMQ_MNESIA_BASE=str(home/"db"), RABBITMQ_LOG_BASE=str(home/"logs"),
               RABBITMQ_PID_FILE=str(home/"broker.pid"), RABBITMQ_PLUGINS_EXPAND_DIR=str(home/"expanded"),
               RABBITMQ_ENABLED_PLUGINS_FILE=str(home/"plugins"), ERL_CRASH_DUMP=str(home/"crash.dump"))
    mapper = start(["epmd", "-port", str(epmd), "-address", "127.0.0.1"])
    wait_until(mapper, lambda: accepts(epmd), "EPMD")
    mq = start([BROKER])
    wait_until(mq, lambda: accepts(broker), "RabbitMQ")
    settings = f"""[testServer]
BROKER_HOST = 127.0.0.1
BROKER_PORT = {broker}
USER = labuser
PASSWORD = {key}
VHOST = applyweek_qa
EXCHANGE = testExchange
QUEUE = testQueue
EXCHANGE_TYPE = topic
"""
    (home/"testRabbitMQ.ini").write_text(settings)
    (home/"applyweek-qa-frontend").mkdir()
    (home/"applyweek-qa-frontend/testRabbitMQ.ini").write_text(settings)
    shutil.copyfile(home/"get_host_info.inc", home/"applyweek-qa-frontend/get_host_info.inc")
    (home/".config/applyweek").mkdir(parents=True)
    (home/".config/applyweek/collector-qa.ini").write_text(settings)
    connect = """$params=parse_ini_file('testRabbitMQ.ini',true)['testServer'];
    $conn=new AMQPConnection(['host'=>'127.0.0.1','port'=>(int)$params['BROKER_PORT'],
        'login'=>'labuser','password'=>$params['PASSWORD'],'vhost'=>'applyweek_qa']);
    $conn->connect(); $ch=new AMQPChannel($conn);"""
    execute(["php","-r",connect+"""
        $e=new AMQPExchange($ch); $e->setName('testExchange'); $e->setType('topic');
        $e->declareExchange();
        foreach (['testQueue','applyweek.errors'] as $name) {
            $q=new AMQPQueue($ch); $q->setName($name); $q->declareQueue();
        }
    """])
    worker = start(["php", "testRabbitMQServer.php"])
    webserver = start(["php", "-S", "127.0.0.1:"+str(web), "-t", "sample"])
    wait_until(webserver, lambda: accepts(web), "PHP")
    if city:
        city_checks(home, web, webserver, client, execute)
        check_events(execute, connect, 1)
        if demo:
            # Only the disposable preview has this marker. The browser test checks it before signup.
            (home / "sample" / "demo-only.txt").write_text("ApplyWeek temporary demo\n")
            print("READY   http://127.0.0.1:8091/register.php")
            print("Temporary demo, isolated accounts. Ends after 60 minutes or Control-C.")
            until = time.monotonic() + 3600
            while time.monotonic() < until:
                check(all(service.poll() is None for service in processes), "Preview service stopped")
                time.sleep(2)
        return

    # Supply stable source records. The collector, broker and worker are real.
    (home/"api.php").write_text("""<?php
    class JobsAPI extends ArrayObject {
        public $context;
        private $body;
        function stream_open($url,$mode,$options,&$opened) {
            $this[0]='HTTP/1.1 200 OK';
            $base=['agency'=>'NYC','posting_type'=>'External'];
            $this->body=json_encode([
                $base+['job_id'=>'11','business_title'=>'Network Technician','career_level'=>'Entry-Level'],
                $base+['job_id'=>'12','business_title'=>'Design Intern','career_level'=>'Student']]);
            return true;
        }
        function stream_read($length) {
            $bytes=substr($this->body,0,$length);
            $this->body=substr($this->body,$length);
            return $bytes;
        }
        function stream_stat(){return [];}
        function stream_eof(){return $this->body==='';}
    }
    stream_wrapper_unregister('https');
    stream_wrapper_register('https',JobsAPI::class);
    """)
    for _ in range(2):
        check(worker.poll() is None, "PHP worker stopped")
        result = execute(["php", "-d", "auto_prepend_file=api.php",
                          "datasource/collect_jobs.php", "--qa"])
        check("Saved/updated 2" in result, "Collector confirmation")
    check(execute(client, "SELECT COUNT(*) FROM lab.applyweek_jobs") == '2', "Idempotent import")
    print("PASS duplicate imports over private RabbitMQ to MySQL")
    check("PASS qa" in execute(["php", str(ROOT/"tools/readiness.php"), "qa"]),
          "Release readiness against a separate configuration folder")
    print("PASS QA release preflight against private worker")
    check_site(home, web, simulate_timeout=False)
    check_events(execute, connect, 2)


def check_events(execute, connect, expected):
    execute(["php", "-r", connect+"""
        $q=new AMQPQueue($ch); $q->setName('applyweek.errors');
        for ($i=0;$i<(int)$argv[1];$i++) {
            $m=$q->get(AMQP_AUTOACK);
            if (!$m) exit(1);
            $event=json_decode($m->getBody(),true);
            if ($event['event']!=='registration_duplicate' || $event['environment']!=='qa'
                || strlen($event['event_id'])!==32) exit(2);
        }
    """, str(expected)])
    print(f"PASS duplicate registration events with QA tags and IDs: {expected}")


def stop(process):
    if process.poll() is None:
        os.killpg(process.pid, signal.SIGTERM)
        try:
            process.wait(timeout=12)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()


if __name__ == "__main__":
    check(os.geteuid() != 0 and sys.argv[1:] in (["--run"], ["--city"], ["--demo"]),
          "Run as a regular user with --run (fixtures) --city (NYC Open Data) or --demo (preview)")
    def disconnect(*_):
        raise SystemExit(0)
    for sig in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, disconnect)
    os.umask(0o077)
    with TemporaryDirectory(prefix='aw-stack-', dir='/tmp') as temp:
        procs = []
        with (Path(temp)/"output.log").open('w') as output:
            try:
                exercise(Path(temp), procs, output, city=sys.argv[1] in ("--city", "--demo"), demo=sys.argv[1] == "--demo")
            finally:
                for proc in reversed(procs):
                    stop(proc)
    print('PASS temporary services stopped')
