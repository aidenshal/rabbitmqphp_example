"""Use mock systemd records and temporary, fictional PHP settings."""
from contextlib import redirect_stdout
from importlib.util import module_from_spec, spec_from_file_location
from io import StringIO
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

path = Path(__file__).resolve().parents[1] / "deploy/hosts/role_check.py"
spec = spec_from_file_location("role_check", path)
audit = module_from_spec(spec)
spec.loader.exec_module(audit)

NOW = 1700000000
MIRROR = "applyweek-mirror@qa"
PUBLISHER = "applyweek-snapshots"


def row(base, message, age=5, run="a"):
    return json.dumps({"_SYSTEMD_UNIT": base + ".service",
                       "_SYSTEMD_INVOCATION_ID": run * 32,
                       "__REALTIME_TIMESTAMP": str((NOW - age) * 1_000_000),
                       "MESSAGE": message})


class RoleCheckTest(unittest.TestCase):
    def setUp(self):
        self.entries = [row(MIRROR, "Verified qa event count 6")]
        self.timer = "enabled"
        self.result = "success"
        self.match = True
        calls = patch.object(audit, "read", side_effect=self.fixture)
        clock = patch.object(audit.time, "time", return_value=NOW)
        calls.start()
        clock.start()
        self.addCleanup(calls.stop)
        self.addCleanup(clock.stop)

    def fixture(self, binary, *args):
        if binary == "/usr/bin/journalctl":
            return "\n".join(self.entries)
        self.assertEqual(binary, "/usr/bin/systemctl")
        name = args[-1]
        base, kind = name.rsplit(".", 1)
        state = f"Id={name}\nLoadState=loaded\n"
        if kind == "timer":
            trigger = base if self.match else "another-service"
            return state + f"Triggers={trigger}.service\nActiveState=active\nUnitFileState={self.timer}\n"
        user = "aidens" if base == PUBLISHER else "applyweek-logs"
        cmd = ("/usr/bin/bash /opt/applyweek/logging/publish.sh" if base == PUBLISHER
               else "/usr/bin/python3 /opt/applyweek/logging/mirror.py qa")
        return (state + f"User={user}\nExecStart={{ argv[]={cmd} ; }}\n"
                f"Type=oneshot\nActiveState=inactive\nResult={self.result}\nExecMainStatus=0\n")

    def test_real_timer_and_fresh_output_needed(self):
        self.assertIn("6 events", audit.mirror("qa"))
        self.timer = "disabled"
        with self.assertRaises(ValueError):
            audit.mirror("qa")
        self.timer = "enabled"
        self.match = False
        with self.assertRaises(ValueError):
            audit.mirror("qa")
        self.match = True
        self.result = "exit-code"
        with self.assertRaises(ValueError):
            audit.mirror("qa")

    def test_reject_stale_future_foreign_or_missing_events(self):
        for entry in [row(MIRROR, "Verified qa event count 1", age=180),
                      row(MIRROR, "Verified qa event count 1", age=-1),
                      row(MIRROR, "Verified dev event count 1"),
                      row("unrelated", "Verified qa event count 1"), ""]:
            self.entries = [entry]
            with self.assertRaises(ValueError):
                audit.mirror("qa")

    def test_no_fallback_or_untrusted_output(self):
        self.entries.append(row(MIRROR, "PRIVATE diagnostic message", run="b"))
        output = StringIO()
        with redirect_stdout(output):
            self.assertFalse(audit.check("qa mirror", audit.mirror, "qa"))
            self.entries = ["PRIVATE malformed json"]
            self.assertFalse(audit.check("qa mirror", audit.mirror, "qa"))
        self.assertNotIn("PRIVATE", output.getvalue())

    def test_one_complete_publication_required(self):
        self.entries = [row(PUBLISHER, f"Published {env} log snapshot, 0 bytes") for env in audit.VHOST]
        self.assertIn("one run", audit.publisher())
        self.entries[-1] = row(PUBLISHER, "Published prod log snapshot, 0 bytes", run="b")
        with self.assertRaises(ValueError):
            audit.publisher()

    def test_service_args_reject_other_environment(self):
        state = audit.service(MIRROR, "applyweek-logs", scheduled=True)
        with self.assertRaises(ValueError):
            audit.command(state, "/usr/bin/python3 /opt/applyweek/logging/mirror.py prod")

    def test_replica_requires_checkpoint_and_filters_from_one_run(self):
        base = "applyweek-hsb-check"
        first = "PASS login only, no Dev or QA schema. I/O and SQL running. TLS enabled."
        last = "PASS read-only, Unix socket only. Applied through binlog.000058 123"
        self.entries = [row(base, first), row(base, last)]
        daemon = {"ExecStart": "{ argv[]=/usr/sbin/mysqld --defaults-file=/etc/applyweek-hsb/standby.conf ; }"}
        checker = {"ExecStart": "{ argv[]=/usr/bin/python3 -IB /etc/applyweek-hsb/production_copy.py --health ; }"}
        def unit(name, *args, **options):
            return checker if name == base else daemon
        with patch.object(audit, "service", side_effect=unit):
            self.assertIn("checkpoint verified", audit.replica())
            self.entries[1] = row(base, last, run="b")
            with self.assertRaises(ValueError):
                audit.replica()
            self.entries = [row(base, first), row(base, "FAIL checkpoint not reached")]
            with self.assertRaises(ValueError):
                audit.replica()

    def test_no_stale_or_wrong_collector_results(self):
        base = "applyweek-collector@dev"
        self.entries = [row(base, "Collector target: dev"), row(base, "Saved/updated 20 postings.")]
        folder = Path("/opt/applyweek/collector-dev.abcdef12")
        state = {"ExecStart": f"{{ argv[]=/usr/bin/php {folder}/datasource/collect_jobs.php --dev ; }}"}
        with patch.object(audit, "service", return_value=state), \
             patch.object(audit, "working_folder", return_value=folder), \
             patch.object(audit, "config"):
            self.assertIn("saved 20 jobs", audit.collector("dev"))
            self.entries[0] = row(base, "Collector target: qa")
            with self.assertRaises(ValueError):
                audit.collector("dev")
            self.entries[0] = row(base, "Collector target: dev", age=audit.DAY_LIMIT)
            with self.assertRaises(ValueError):
                audit.collector("dev")


class ConfigTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which("php"), "PHP CLI required")
    def test_wrong_database_or_vhost_rejected(self):
        php = shutil.which("php")
        original_read = audit.read
        with TemporaryDirectory() as temp, patch.object(audit, "read", lambda _, *a: original_read(php, *a)):
            mq, db = Path(temp) / "test.ini", Path(temp) / "db.ini"
            mq.write_text("[testServer]\nVHOST=applyweek_qa\nQUEUE=testQueue\n")
            db.write_text("database=applyweek_qa\n")
            audit.config("qa", mq, db)
            with self.assertRaises(audit.subprocess.CalledProcessError):
                audit.config("prod", mq)
            db.write_text("database=login\n")
            with self.assertRaises(audit.subprocess.CalledProcessError):
                audit.config("qa", mq, db)


if __name__ == "__main__":
    unittest.main()
