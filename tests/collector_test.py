"""Exercise the real CLI without contacting the city, RabbitMQ or a database."""
from pathlib import Path
from tempfile import TemporaryDirectory
from shutil import copyfile
import os
import subprocess

root = Path(__file__).resolve().parents[1]

def check(case, args, code, message, target="testhost"):
    result = subprocess.run(
        ["php", "-n", "-d", "auto_prepend_file=tests/collector_stubs.php",
         "datasource/collect_jobs.php", *args],
        cwd=work, capture_output=True, text=True, timeout=5,
        env=dict(os.environ, HOME=str(work), TEST_CASE=case, EXPECTED_VHOST=target)
    )
    output = result.stderr if code else result.stdout
    if result.returncode != code or message not in output:
        raise RuntimeError((case, result.returncode, result.stderr, result.stdout))
    print("PASS", case)

with TemporaryDirectory() as scratch:
    work = Path(scratch)
    for name in ["datasource/collect_jobs.php", "datasource/collector_config.php", "logging/events.php",
                 "path.inc", "get_host_info.inc", "rabbitMQLib.inc", "tests/collector_stubs.php"]:
        (work / name).parent.mkdir(parents=True, exist_ok=True)
        copyfile(root / name, work / name)
    (work / "host.ini").touch()
    check("preview", ["--preview"], 0, "Fetched 1")
    check("unknown", ["--typo"], 1, "Usage:")
    check("conflicting", ["--qa", "--prod"], 1, "Usage:")
    check("missing", ["--dev"], 1, "Missing or mismatched")
    config = """[testServer]
BROKER_HOST = 127.0.0.1
BROKER_PORT = 5672
USER = offline
PASSWORD = offline
VHOST = testhost
QUEUE = testQueue
EXCHANGE = testExchange
"""
    (work / "testRabbitMQ.ini").write_text(config)
    settings = work / ".config/applyweek"
    settings.mkdir(parents=True)
    (settings / "collector-qa.ini").write_text(config)
    check("wrong vhost", ["--qa"], 1, "mismatched")
    for env in ("dev", "qa"):
        target = "applyweek_" + env
        (settings / f"collector-{env}.ini").write_text(config.replace("testhost", target))
        check(env, ["--" + env], 0, "Saved/updated 1", target)
    check("default", [], 0, "Saved/updated 1")
    check("production", ["--prod"], 0, "Saved/updated 1")
    check("connect", [], 1, "Mock connection error")
    check("timeout", [], 1, "Consumer timeout")
    check("rejected", [], 1, "worker did not confirm")
