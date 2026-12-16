"""Exercise the release checker offline. No live accounts, sockets or credentials."""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import frontend_test as fixture
import live_smoke as smoke


class ReleaseChecks(unittest.TestCase):
    def test_targets(self):
        for env in smoke.LOCAL:
            self.assertEqual(smoke.target(env, None, True, None), smoke.LOCAL[env])
            with self.assertRaises(smoke.Failed):
                smoke.target(env, "https://sample.test", True, None)
        for url, run in [("http://sample.test", False), (None, True)]:
            with self.assertRaises(smoke.Failed):
                smoke.target("prod", url, run, None)
        with self.assertRaises(smoke.Failed):
            smoke.Browser("https://sample.test").page("register.php", {"test": "data"})

    def test_public_pages(self):
        client = Mock()
        client.page.side_effect = ["1.0.12", '<form action="login.php">',
                                   '<form action="register.php"><select name="career_level"></select>'
                                   '<input name="keywords"></form>', None, None, None]
        smoke.check_pages(client, "prod", "1.0.12", False, print)
        self.assertEqual([call.args for call in client.page.call_args_list],
                         [(page,) for page in ("version.txt", "login.php", "register.php", *smoke.PRIVATE)])
        client.page.side_effect = ["1.0.11"]
        with self.assertRaises(smoke.Failed):
            smoke.check_pages(client, "qa", "1.0.12", True, print)

    def test_stale_php_after_switch(self):
        login = '<form action="login.php"></form>'
        old = '<form action="register.php"></form>'
        client = Mock()
        client.page.side_effect = ["1.0.10", login, old, None, None]
        smoke.check_pages(client, "prod", None, False, print)
        self.assertEqual(client.page.call_count, 5)
        for body in (old, '<?php echo "unexpected source"; ?>' + old,
                     '<form action="register.php"><select name="career_level"></select></form>'):
            client.page.side_effect = ["1.0.12", login, body]
            with self.assertRaises(smoke.Failed):
                smoke.check_pages(client, "prod", "1.0.12", False, print)

    def test_account_flow(self):
        # Use the actual PHP templates with the existing fake backend.
        fixture.FrontendTest.setUpClass()
        self.addCleanup(fixture.FrontendTest.doClassCleanups)
        page = fixture.FrontendTest().page
        first = page("dashboard")
        second = page("dashboard", reply=dict(fixture.DATA, username="intern",
                      preferences=dict(career_level="Student", keywords=""), recommendations=[]))
        jobs = page("jobs")
        saved = dict(fixture.JOB, status="saved", week_start=fixture.DATA["week_start"])
        plan = page("plan", reply=dict(fixture.DATA, plan=[saved]))
        empty = page("plan")
        history = page("plan", query={"view": "history"}, reply=dict(fixture.DATA,
                       history=[dict(fixture.JOB, status="applied")]))
        a, b = Mock(), Mock()
        a.page.side_effect = [None, "already in use", "Invalid username or password", None,
                              first, jobs, None, plan, None, history, empty, second] + [None]*4
        b.page.side_effect = [None, None, second, None, first, empty, empty, first] + [None]*4
        with patch.object(smoke, "Browser", side_effect=[a, b]):
            smoke.exercise(smoke.LOCAL["qa"], ["student", "intern"], print)
        for client in (a, b):
            self.assertEqual(client.page.call_args_list[-4].args[0], "logout.php")
            self.assertEqual(client.page.call_args_list[-1].kwargs, {"redirect": "login.php"})

    def test_report(self):
        with TemporaryDirectory() as home, patch.dict("os.environ", HOME=home), \
                patch("sys.argv", ["live_smoke.py", "qa", "--run"]), \
                patch.object(smoke, "Browser") as browser, redirect_stdout(StringIO()):
            browser.return_value.page.side_effect = OSError("private details")
            self.assertEqual(smoke.main(), 1)
            log, = Path(home).rglob("*.log")
            self.assertEqual(log.stat().st_mode & 0o777, 0o600)
            self.assertNotIn("private details", log.read_text())


if __name__ == "__main__":
    unittest.main()
