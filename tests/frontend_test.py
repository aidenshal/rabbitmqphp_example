"""Exercise the signed-in pages offline with Python 3 and the PHP CLI."""
import hmac
import json
from pathlib import Path
from shutil import copyfile
import subprocess
from tempfile import TemporaryDirectory
import unittest

SOURCE = Path(__file__).resolve().parents[1] / "sample"
TOKEN = "a" * 64
JOB = dict(job_id="123", title="Network Analyst", agency="Technology",
           career_level="Entry-Level", collected_at="2026-12-15 10:00:00", status="")
PREFS = dict(career_level="Entry-Level", keywords="network, help desk")
DATA = dict(ok=True, username="student", preferences=PREFS, week_start="2026-12-14",
            jobs=[JOB], recommendations=[JOB], plan=[], history=[])

# Capture the HTTP status even when PHP calls exit after a redirect.
RUN_PAGE = """
[$page, $_COOKIE, $_GET, $_POST, $reply] = json_decode(stream_get_contents(STDIN), true);
$_SERVER['REQUEST_METHOD'] = $_POST ? 'POST' : 'GET';
register_shutdown_function(function () {
    fwrite(STDERR, 'status=' . (http_response_code() ?: 200));
});
require 'sample/' . $page . '.php';
"""

MOCK_CLIENT = """<?php
class rabbitMQClient {
    function send_request($message, $throwOnError = false) {
        global $reply;
        fwrite(STDERR, json_encode($message) . PHP_EOL);
        if (!$throwOnError) throw new Exception('Expected exceptions to be enabled.');
        if ($reply === 'offline') throw new Exception('Private connection details.');
        return $reply;
    }
}
"""


def csrf(page):
    return hmac.digest(TOKEN.encode(), ("planner-" + page).encode(), "sha256").hex()


class FrontendTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        (cls.root / "sample").mkdir()
        for name in ["dashboard.php", "jobs.php", "plan.php", "planner.php"]:
            copyfile(SOURCE / name, cls.root / "sample" / name)
        (cls.root / "path.inc").touch()
        (cls.root / "get_host_info.inc").touch()
        (cls.root / "rabbitMQLib.inc").write_text(MOCK_CLIENT)

    def page(self, name, *, token=TOKEN, query=None, form=None, reply=DATA,
             status=200, request=None, blocked=False):
        inputs = [name, {"IT490_SESSION": token}, query or {}, form or {}, reply]
        result = subprocess.run(["php", "-n", "-r", RUN_PAGE], cwd=self.root,
                                input=json.dumps(inputs), text=True, capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stderr.endswith(f"status={status}"), result.stderr)
        if blocked:
            self.assertEqual(result.stderr, f"status={status}")  # No RPC call
        else:
            sent = json.loads(result.stderr.splitlines()[0])
            self.assertEqual(sent, dict(request or {"type": "get_jobs"}, token=TOKEN))
        self.assertNotRegex(result.stdout, "Warning:|Fatal error:|Deprecated:|Private connection")
        self.assertNotIn(TOKEN, result.stdout)
        return result.stdout

    def test_session_and_errors(self):
        for name in ["dashboard", "jobs", "plan"]:
            self.page(name, token="", status=302, blocked=True)
            self.page(name, token=["bad"], status=302, blocked=True)
            self.page(name, reply=dict(ok=False, error="unauthorized"), status=303)
            self.page(name, reply="offline", status=503)
            self.page(name, reply=dict(DATA, plan=None), status=503)
            self.page(name, form={"csrf": "wrong"}, status=403, blocked=True)

    def test_dashboard_and_search(self):
        html = self.page("dashboard")
        for text in ["This week’s matches", "Network Analyst", "network, help desk", csrf("dashboard")]:
            self.assertIn(text, html)
        html = self.page("jobs")
        for text in ['id="filters"', "Technology", "Entry-Level", csrf("jobs")]:
            self.assertIn(text, html)
        new = dict(DATA, preferences=dict(career_level="", keywords=""), recommendations=[])
        self.assertIn("Recent city jobs", self.page("dashboard", reply=new))

    def test_empty_states(self):
        empty = dict(DATA, jobs=[], recommendations=[])
        for name in ["dashboard", "jobs"]:
            self.assertIn("No listings yet", self.page(name, reply=empty))
        self.assertIn("No saved jobs", self.page("plan", reply=empty))
        no_matches = dict(DATA, recommendations=[])
        self.assertIn("No new matches", self.page("dashboard", reply=no_matches))

    def test_plan_and_history(self):
        saved = dict(JOB, status="saved", week_start="2026-12-14")
        self.assertIn("Saved for this week", self.page("plan", reply=dict(DATA, plan=[saved])))
        # A late evening decision in NYC can have the next day's date in UTC.
        old = dict(JOB, status="dismissed", updated_at="2026-12-15 02:09:00")
        html = self.page("plan", query={"view": "history"}, reply=dict(DATA, history=[old]))
        self.assertIn("Dec 14, 2026", html)
        self.assertIn("Undo dismissal", html)

    def test_clean_output(self):
        text = '"><script>alert(1)</script>'
        reply = dict(DATA, username=text, recommendations=[dict(JOB, title=text)],
                     preferences=dict(PREFS, keywords=text))
        html = self.page("dashboard", reply=reply)
        self.assertNotIn(text, html)
        self.assertIn("&lt;script&gt;", html)

    def test_preferences(self):
        form = dict(action="save_preferences", csrf=csrf("dashboard"), **PREFS)
        self.page("dashboard", form=form, reply={"ok": True}, status=303,
                  request=dict(type="save_preferences", **PREFS))
        for bad in [dict(career_level="Other"), dict(keywords="a" * 121), dict(keywords=[])]:
            self.page("dashboard", form=dict(form, **bad), status=400, blocked=True)

    def test_actions(self):
        for name in ["dashboard", "jobs", "plan"]:
            form = dict(action="set_job_status", csrf=csrf(name), job_id="123", username="ignored")
            for status in ["saved", "applied", "dismissed", "clear"]:
                self.page(name, form=dict(form, status=status), reply={"ok": True}, status=303,
                          request=dict(type="set_job_status", job_id="123", status=status))
            self.page(name, form=dict(form, status="other"), status=400, blocked=True)
            self.page(name, form=dict(form, status="saved", job_id="bad"), status=400, blocked=True)


if __name__ == "__main__":
    unittest.main()
