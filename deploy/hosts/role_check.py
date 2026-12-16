"""Read-only D07/D09/D11/D13 evidence. Run as the regular operator on each server."""
import ast
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time

VHOST = {"dev": "applyweek_dev", "qa": "applyweek_qa", "prod": "testhost"}
HOME = Path("/home/aiden_shal")
LOGGING = Path("/opt/applyweek/logging")
MAX_AGE = 180
DAY_LIMIT = 26 * 3600  # Allow for the longer day when daylight saving time ends.


def require(condition):
    if not condition:
        raise ValueError()


def read(*command):
    # Never stream command output, exceptions, credentials or journal text to the screen.
    return subprocess.run(command, check=True, timeout=12, text=True,
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"}).stdout


def unit(name):
    fields = "Id,LoadState,ActiveState,UnitFileState,User,ExecStart,WorkingDirectory," \
             "MainPID,Triggers,Result,ExecMainStatus,Type"
    output = read("/usr/bin/systemctl", "show", "--no-pager", "-p", fields, name)
    values = dict(line.split("=", 1) for line in output.splitlines())
    require(values["Id"] == name and values["LoadState"] == "loaded")
    return values


def service(base, account, scheduled=False):
    name = base + ".service"
    if scheduled:
        timer = unit(base + ".timer")
        require(timer["UnitFileState"] == "enabled" and timer["ActiveState"] == "active")
        require(timer["Triggers"].split() == [name])
    state = unit(name)
    require(state["User"] == account and state["Result"] == "success")
    if scheduled:
        # A oneshot is normally inactive after it finishes. Don't pass an unfinished run.
        require(state["Type"] == "oneshot" and state["ActiveState"] == "inactive")
        require(state["ExecMainStatus"] == "0")
    else:
        require(state["UnitFileState"] == "enabled" and state["ActiveState"] == "active")
        require(int(state["MainPID"]) > 0)
    return state


def command(state, expected):
    # These specific units have one ExecStart and no arguments containing spaces.
    commands = re.findall(r"argv\[\]=([^;]+);", state["ExecStart"])
    require(len(commands) == 1 and commands[0].split() == expected.split())


def working_folder(state, expected_pattern):
    folder = Path(state["WorkingDirectory"])
    require(re.fullmatch(expected_pattern, str(folder)) and folder.is_dir())
    if int(state["MainPID"]) > 0:
        require((Path("/proc") / state["MainPID"] / "cwd").samefile(folder))
    return folder


def config(env, path, database=None):
    # Match the PHP application's INI parsers. Only a fixed success marker is returned.
    code = '''
    $mq = @parse_ini_file($argv[1], true)["testServer"] ?? [];
    if (($mq["VHOST"] ?? null) !== $argv[2] || ($mq["QUEUE"] ?? null) !== "testQueue") exit(1);
    if (isset($argv[3])) {
        $db = @parse_ini_file($argv[3], false, INI_SCANNER_RAW);
        if (($db["database"] ?? null) !== $argv[4]) exit(1);
    }
    echo "ok";
    '''
    args = [] if database is None else [str(database), "login" if env == "prod" else VHOST[env]]
    require(read("/usr/bin/php", "-n", "-r", code, str(path), VHOST[env], *args) == "ok")


def web(env):
    if env == "prod":
        root = Path("/srv/applyweek/prod/published/current")
        for port in (9101, 9102):
            state = service(f"applyweek-origin@{port}", "www-data")
            command(state, "/usr/sbin/apache2 -f /etc/applyweek/origin.conf -DFOREGROUND")
        origin = Path("/etc/applyweek/origin.conf").read_text()
        require(re.findall(r"(?m)^\s*DocumentRoot\s+(\S+)", origin) == [str(root / "sample")])
        target = Path("/var/www/testRabbitMQ.ini")
        detail = "two active origins, production INI link only"
    else:
        port = {"dev": 8085, "qa": 8083}[env]
        state = service(f"applyweek-{env}-web", "aiden_shal")
        command(state, f"/usr/bin/php -S 127.0.0.1:{port} -t sample")
        root = working_folder(state, f"{HOME}/applyweek-deploy/{env}/current")
        target = HOME / f"applyweek-{env}-frontend/testRabbitMQ.ini"
        detail = f"port {port}, vhost {VHOST[env]}"
    require(root.resolve(strict=True).parent == root.parent / "releases")
    ini = root / "testRabbitMQ.ini"
    require(ini.is_symlink() and ini.resolve(strict=True) == target and ini.is_file())
    if env != "prod":
        config(env, ini)
    return detail


def worker(env):
    suffix = "" if env == "prod" else "-" + env
    state = service("applyweek-backend" + suffix, "aiden_shal")
    folder = working_folder(state, rf"/opt/applyweek/workers/{env}\.[A-Za-z0-9]{{8}}")
    command(state, f"/usr/bin/php {folder}/testRabbitMQServer.php")
    original = HOME / ("git/applyweek-integration" if env == "prod" else f"applyweek-{env}-backend")
    for link in ("testRabbitMQ.ini", "config"):
        require((folder / link).is_symlink() and (folder / link).samefile(original / link))
    config(env, folder / "testRabbitMQ.ini", folder / "config/private/database.ini")
    return f"vhost {VHOST[env]}, database {'login' if env == 'prod' else VHOST[env]}"


def writer(env):
    state = service(f"applyweek-{env}-logwriter", "aidens")
    file = LOGGING / f"{env}_log_writer.py"
    command(state, f"/usr/bin/python3 -B {file}")
    # Parse the installed Python files as data, without starting a second listener.
    expected = f'from writer import run\nif __name__ == "__main__": run("{env}")'
    require(ast.dump(ast.parse(file.read_text())) == ast.dump(ast.parse(expected)))
    tree = ast.parse((LOGGING / "writer.py").read_text())
    hosts = [ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
             and any(isinstance(t, ast.Name) and t.id == "HOSTS" for t in n.targets)]
    require(hosts == [VHOST])
    return f"active writer, vhost {VHOST[env]}"


def recent(base, limit=MAX_AGE):
    """Get only the latest journaled invocation. Never combine successes from different runs."""
    now = int(time.time())
    name = base + ".service"
    args = ["--boot"] if limit == MAX_AGE else []
    lines = read("/usr/bin/journalctl", "--quiet", "--no-pager", *args, "-n", "64",
                 "--since", f"@{now - limit}", "-o", "json",
                 "--output-fields=MESSAGE,_SYSTEMD_UNIT,_SYSTEMD_INVOCATION_ID",
                 "_SYSTEMD_UNIT=" + name)
    rows = [json.loads(line) for line in lines.splitlines()]
    key = "_SYSTEMD_INVOCATION_ID"
    require(rows and re.fullmatch("[0-9a-f]{32}", rows[-1][key]))
    messages = []
    for row in rows:
        if row[key] == rows[-1][key]:
            require(row["_SYSTEMD_UNIT"] == name and isinstance(row["MESSAGE"], str))
            age = now - int(row["__REALTIME_TIMESTAMP"]) // 1_000_000
            require(0 <= age < limit)
            messages.append(row["MESSAGE"])
    return messages, age


def replica():
    daemon = service("applyweek-hsb", "applyweek-hsb")
    command(daemon, "/usr/sbin/mysqld --defaults-file=/etc/applyweek-hsb/standby.conf")
    base = "applyweek-hsb-check"
    state = service(base, "", scheduled=True)
    command(state, "/usr/bin/python3 -IB /etc/applyweek-hsb/production_copy.py --health")
    messages, age = recent(base)
    require(len(messages) == 2)
    require(messages[0] == "PASS login only, no Dev or QA schema. I/O and SQL running. TLS enabled.")
    require(re.fullmatch(r"PASS read-only, Unix socket only\. Applied through [a-zA-Z0-9_.-]+ [0-9]+", messages[1]))
    return f"one read-only receiver, login schema, local socket, TLS and checkpoint verified {age}s ago"


def mirror(env):
    base = "applyweek-mirror@" + env
    state = service(base, "applyweek-logs", scheduled=True)
    command(state, f"/usr/bin/python3 {LOGGING}/mirror.py {env}")
    messages, age = recent(base)
    require(len(messages) == 1)
    match = re.fullmatch(rf"Verified {env} event count ([0-9]{{1,8}})", messages[0])
    require(match)
    return f"timer enabled and active, verified {int(match[1])} events {age}s ago"


def publisher():
    base = "applyweek-snapshots"
    state = service(base, "aidens", scheduled=True)
    command(state, f"/usr/bin/bash {LOGGING}/publish.sh")
    messages, age = recent(base)
    require(len(messages) == len(VHOST))
    for env, message in zip(VHOST, messages):
        require(re.fullmatch(rf"Published {env} log snapshot, [0-9]{{1,7}} bytes", message))
    return f"timer enabled and active, published dev, qa and prod in one run {age}s ago"


def collector(env):
    base = "applyweek-collector" + ("" if env == "prod" else "@" + env)
    state = service(base, "aiden", scheduled=True)
    folder = working_folder(state, rf"/opt/applyweek/collector-{env}\.[A-Za-z0-9]{{8}}")
    command(state, f"/usr/bin/php {folder}/datasource/collect_jobs.php --{env}")
    ini = Path(f"/home/aiden/.config/applyweek/collector-{env}.ini")
    if env == "prod":
        ini = folder / "testRabbitMQ.ini"
        require(ini.resolve(strict=True) == Path("/home/aiden/git/rabbitmqphp_example/testRabbitMQ.ini"))
    config(env, ini)
    messages, age = recent(base, DAY_LIMIT)
    require(messages[0] == f"Collector target: {env}")
    saved = re.fullmatch(r"Saved/updated ([1-9][0-9]?) postings\.", messages[-1])
    require(saved and int(saved[1]) <= 20)
    return f"vhost {VHOST[env]}, timer enabled and active, saved {int(saved[1])} jobs {age}s ago"


def check(label, test, *args):
    try:
        result = test(*args)
    except Exception as failure:
        # A line number is enough for troubleshooting. Exception text can include INI data.
        trace = failure.__traceback__
        while trace.tb_next and trace.tb_next.tb_frame.f_globals is globals():
            trace = trace.tb_next
        print("FAIL", label, "— evidence missing or unexpected at role_check.py line", trace.tb_lineno)
        return False
    print("PASS", label, "—", result)
    return True


def main():
    roles = {"it490server": web, "it490server2": worker, "it490server3": writer, "it490server4": collector}
    host = socket.gethostname().split(".")[0]
    if host not in roles or os.geteuid() == 0 or len(sys.argv) != 1:
        print("Run as the regular operator on an ApplyWeek server with no arguments.")
        return 2
    role = roles[host]
    print("ApplyWeek", host, "— D07, D09, D11 and D13")
    results = [check(f"{env} {role.__name__}", role, env) for env in VHOST]
    if role == worker:
        results.append(check("Production replica", replica))
    if role == writer:
        results.append(check("snapshot publisher", publisher))
    else:
        results.extend(check(f"{env} mirror", mirror, env) for env in VHOST)
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
