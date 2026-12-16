"""Verify broker grants and log fanout on one disposable, loopback-only node."""
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "deploy/hosts"))
from stack_lab import BROKER, accepts, check, port, stop, wait_until
import accounts
import broker


def prepare(home, number):
    # Each role has its own temporary HOME. Never read installed settings.
    for host, role in accounts.NODES.items():
        directory = home / role
        accounts.ROOT = directory / ".config/applyweek"
        (home / (role + ".json")).write_text(json.dumps(accounts.create(role)))
        logs = directory / "logs"
        for env in accounts.ENVS:
            (logs / env).mkdir(parents=True)

        # Keep the actual publisher, queue and validation logic. Only replace
        # machine-specific settings in copies inside this test's directory.
        script = (ROOT / "logging/snapshot.php").read_text()
        settings = {"gethostname()": repr(host), "'100.95.194.75'": "'127.0.0.1'",
                    "'port' => 5672": "'port' => " + str(number),
                    "'/etc/applyweek/snapshot.password'": repr(str(accounts.ROOT / "snapshot.password")),
                    "/var/log/applyweek": str(logs)}
        for old, new in settings.items():
            check(script.count(old) == 1, "Check test snapshot paths before running")
            script = script.replace(old, new)
        (directory / "snapshot.php").write_text(script)
        mirror = (ROOT / "logging/mirror.py").read_text()
        check(mirror.count("/var/log/applyweek") == 1, "Check test mirror paths")
        (directory / "mirror.py").write_text(mirror.replace("/var/log/applyweek", str(logs)))

    data = broker.definitions(home, set())
    # Existing sites already have the three vhosts and request queues.
    data["vhosts"] = [{"name": host} for host in accounts.ENVS.values()]
    for host in accounts.ENVS.values():
        data["exchanges"].append(dict(name="testExchange", type="topic", vhost=host,
                                      durable=True, auto_delete=False, internal=False, arguments={}))
        data["queues"].append(dict(name="testQueue", vhost=host, durable=True,
                                   auto_delete=False, arguments={}))
    (home / "fixture.json").write_text(json.dumps(data))


def start_broker(home, processes, log, setup=prepare):
    number, epmd, dist = [port() for _ in range(3)]
    check(len({number, epmd, dist}) == 3 and min(number, epmd, dist) > 10000,
          "Retry for distinct high ports")
    setup(home, number)
    (home / "plugins").write_text("[].\n")
    (home / "isolated.env").touch()
    (home / "rabbitmq.conf").write_text(f"""listeners.tcp.1 = 127.0.0.1:{number}
distribution.listener.interface = 127.0.0.1
definitions.import_backend = local_filesystem
definitions.local.path = {home}/fixture.json
disk_free_limit.absolute = 100MB
""")
    env = {"PATH": "/usr/sbin:/usr/bin:/bin", "HOME": str(home), "LANG": "C.UTF-8"}
    env.update(ERL_EPMD_PORT=str(epmd), ERL_EPMD_ADDRESS="127.0.0.1",
               RABBITMQ_NODENAME="awlogs" + secrets.token_hex(5) + "@localhost",
               RABBITMQ_DIST_PORT=str(dist), RABBITMQ_NODE_PORT=str(number),
               RABBITMQ_NODE_IP_ADDRESS="127.0.0.1", RABBITMQ_SERVER_ADDITIONAL_ERL_ARGS="+S 2:2",
               RABBITMQ_CONF_ENV_FILE=str(home / "isolated.env"),
               RABBITMQ_CONFIG_FILE=str(home / "rabbitmq.conf"),
               RABBITMQ_MNESIA_BASE=str(home / "db"), RABBITMQ_LOG_BASE=str(home / "logs"),
               RABBITMQ_PID_FILE=str(home / "broker.pid"), RABBITMQ_PLUGINS_EXPAND_DIR=str(home / "expanded"),
               RABBITMQ_ENABLED_PLUGINS_FILE=str(home / "plugins"), ERL_CRASH_DUMP=str(home / "crash.dump"))
    for command, endpoint in ((["epmd", "-port", str(epmd), "-address", "127.0.0.1"], epmd),
                              ([BROKER], number)):
        process = subprocess.Popen(command, cwd=home, env=env, stdout=log, stderr=log,
                                   start_new_session=True)
        processes.append(process)
        wait_until(process, lambda: accepts(endpoint), command[0])
    return number


def exercise(home, number):
    def run(role, args, code=0):
        directory = home / role
        env = {"PATH": "/usr/bin:/bin", "HOME": str(directory), "LANG": "C.UTF-8"}
        result = subprocess.run(args, cwd=directory, env=env, capture_output=True, timeout=15)
        check(result.returncode == code, role + " failed at " + args[0] + " " + args[-1])

    for env in accounts.ENVS:
        path = Path("logs") / env / "events.jsonl"
        source = home / "source" / path
        publish = ["php", "snapshot.php", env]
        # A pending old snapshot should be replaced by the latest one.
        source.write_bytes(b"")
        run("source", publish)
        event = {"environment": env, "event": "registration_duplicate",
                 "source_host": "fixture", "event_id": secrets.token_hex(16)}
        expected = (json.dumps(event) + "\n").encode()
        source.write_bytes(expected)
        run("source", publish)
        time.sleep(.12)
        for destination in ("web", "worker", "collector"):
            run(destination, ["python3", "-IB", "mirror.py", env])
            check((home / destination / path).read_bytes() == expected, "Wrong snapshot")
            run(destination, publish, code=3)  # Nothing left in this role's queue.
        source.write_bytes(expected.rstrip())
        run("source", publish, code=1)
        print("PASS", env, "exact latest event on web, worker and collector. Partial input rejected.")

    # Check the importer's anonymous reply queue and binding on this broker.
    for env in ("dev", "qa"):
        run("collector", ["php", "-r", """
            $s=parse_ini_file('.config/applyweek/collector-'.$argv[2].'.ini',true)['testServer'];
            $conn=new AMQPConnection(['host'=>'127.0.0.1','port'=>(int)$argv[1],'login'=>$s['USER'],
                'password'=>$s['PASSWORD'],'vhost'=>$s['VHOST'],'read_timeout'=>3]);
            $conn->connect();
            $ch=new AMQPChannel($conn);
            $reply=new AMQPQueue($ch);
            $reply->setFlags(AMQP_EXCLUSIVE | AMQP_AUTODELETE);
            $reply->declareQueue();
            $requests=new AMQPQueue($ch);
            $requests->setName('testQueue');
            $requests->bind('testExchange','test');
            $ex=new AMQPExchange($ch);
            $ex->setName('testExchange');
            $ex->publish('sample','test');
            $direct=new AMQPExchange($ch);
            $direct->setName('');
            $direct->publish('received',$reply->getName());
            if ($reply->get(AMQP_AUTOACK)->getBody() !== 'received') exit(1);
        """, str(number), env])
    print("PASS Dev and QA importer binding, publish and reply queue permissions")


if __name__ == "__main__":
    check(os.geteuid() != 0 and sys.argv[1:] == ["--run"], "Use a regular account and --run")
    os.umask(0o077)
    with TemporaryDirectory(prefix="aw-snapshot-", dir="/tmp") as tmp:
        home = Path(tmp)
        processes = []
        with (home / "output.log").open("wb") as log:
            try:
                exercise(home, start_broker(home, processes, log))
            finally:
                for process in reversed(processes):
                    stop(process)
    print("PASS disposable node stopped and private files cleaned up")
