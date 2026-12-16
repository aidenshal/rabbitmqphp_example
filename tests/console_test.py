"""Exercise dashboard states using the release tool's disposable repository."""
from contextlib import redirect_stdout
from io import StringIO
import sys
import unittest
from unittest.mock import patch

import release_test  # shares the release test fixture and its deploy import path
import console
import release


class ConsoleTests(unittest.TestCase):
    def setUp(self):
        self.fixture = release_test.Releases()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.output = self.fixture.repo.parent / "report.html"
        for change in [patch.object(console, "watcher", return_value=True),
                       patch.object(console, "probe", side_effect=self.probe)]:
            change.start()
            self.addCleanup(change.stop)

    def probe(self, port, route, cert=None):
        if port == 80:
            return 308, ""
        if route == "/plan.php":
            return 302, ""
        root = release.QA if port == 8083 else release.PROD
        version = console.field(root / "current/sample/version.txt", console.VERSION)
        return 200, version if route == "/version.txt" else ""

    def report(self):
        return console.snapshot()["stages"]

    def test_progress_approval_and_rollback(self):
        self.assertEqual(self.report(), [False] * 4)
        self.fixture.queue("1.0.12")
        self.assertEqual(self.report(), [True, False, False, False])
        release.install()
        self.assertEqual(self.report(), [True, True, False, False])
        release.review("1.0.12", None)
        self.assertEqual(self.report(), [True, True, True, False])
        release.production("1.0.12", None)
        self.assertEqual(self.report(), [True] * 4)
        with patch.object(console, "probe", return_value=(200, "1.0.11")):
            self.assertEqual(self.report(), [True, False, False, False])
        with patch.object(console, "probe", return_value=(200, "1.0.12")):
            self.assertEqual(self.report(), [True, False, False, False])
        release.production("1.0.12", "exercise")
        self.assertEqual(self.report(), [True, True, True, False])
        (release.QA / "current/sample/jobs.php").write_text("extra change")
        self.assertEqual(self.report(), [True, False, False, False])
        release.package("1.0.12").write_bytes(b"bad archive")
        self.assertEqual(self.report(), [False] * 4)

    def test_private_static_snapshot(self):
        self.fixture.queue("1.0.12")
        release.install()
        release.review("1.0.12", None)
        with (release.QA / "release-history.log").open("a") as history:
            history.write("2026-01-01T10:30:00+00:00 GOOD 1.0.2 " + "b" * 64 + " - private note\n")
            history.write("2026-01-01T10:30:00+00:00 GOOD <script> " + "b" * 64 + "\n")
        self.assertEqual({item["version"] for item in console.events()}, {"1.0.2", "1.0.12"})
        with patch.object(sys, "argv", ["console.py", "--output", str(self.output)]):
            console.main()
        page = self.output.read_text()
        self.assertEqual(self.output.stat().st_mode & 0o777, 0o600)
        for text in ("private note", "fixture=true", "SKYLINE_DATA", "RELEASE_DATA"):
            self.assertNotIn(text, page)
        self.assertIn(self.fixture.commit, page)
        self.assertIn("data:image/svg+xml;base64,", page)
        self.assertFalse((release.QA / "request").exists())

    def test_missing_https(self):
        with patch.object(console, "probe", side_effect=[(None, ""), (200, ""), (200, "1.0.10")]):
            prod = console.environment(release.PROD, "unreadable.crt")
        self.assertEqual(prod["port"], 80)
        self.assertFalse(prod["redirect"])
        self.assertEqual(prod["served"], "1.0.10")
        self.assertFalse(prod["verified"])


if __name__ == "__main__":
    with redirect_stdout(StringIO()):
        unittest.main()
