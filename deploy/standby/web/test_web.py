"""Offline checks. No network requests, service changes, credentials or failover."""
import hashlib
from importlib.util import module_from_spec, spec_from_file_location
import io
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
spec = spec_from_file_location("private_web", HERE/"install.py")
web = module_from_spec(spec)
spec.loader.exec_module(web)


def archive(problem=None):
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz") as tar:
        files = {name: b"example" for name in web.FILES}
        files["SOURCE_COMMIT"] = b"a"*40
        files["sample/version.txt"] = (b"1.0.11" if problem == "stale" else b"1.0.12") + b"\n"
        if problem == "missing":
            del files["sample/plan.php"]
        if problem == "unexpected":
            files["../testRabbitMQ.ini"] = b"do not extract"
        for name, value in files.items():
            member = tarfile.TarInfo(name)
            if name == "sample/login.php" and problem == "symlink":
                member.type = tarfile.SYMTYPE
                member.linkname = "../testRabbitMQ.ini"
            else:
                member.size = len(value)
            tar.addfile(member, io.BytesIO(value))
            if name == "sample/login.php" and problem == "duplicate":
                tar.addfile(member, io.BytesIO(value))
    return data.getvalue()


class StandbyWeb(unittest.TestCase):
    def test_archive(self):
        data = archive()
        with self.assertRaisesRegex(RuntimeError, "checksum"):
            web.release(data)
        with patch.object(web, "DIGEST", hashlib.sha256(data).hexdigest()):
            self.assertEqual(web.release(data).keys(), web.FILES)
        for problem in ["stale", "missing", "unexpected", "symlink", "duplicate"]:
            data = archive(problem)
            with self.subTest(problem=problem), patch.object(web, "DIGEST", hashlib.sha256(data).hexdigest()):
                with self.assertRaises(RuntimeError):
                    web.release(data)

    def test_private_boundary(self):
        config = (HERE/"apache.conf").read_text()
        unit = (HERE/web.SERVICE).read_text()
        self.assertEqual([line for line in config.splitlines() if line.startswith("Listen ")],
                         ["Listen 127.0.0.1:9443 https"])
        self.assertIn("DocumentRoot "+str(web.SITE/"sample"), config)
        self.assertIn("SSLEngine on", config)
        self.assertIn("Require local", config)
        self.assertIn("IPAddressDeny=any", unit)
        self.assertIn("User="+web.NAME+"\n", unit)
        self.assertIn("ProtectHome=yes", unit)
        self.assertIn("ProtectSystem=strict", unit)
        self.assertIn(b"VHOST=testhost", web.OFFLINE)
        self.assertIn(b"QUEUE=testQueue", web.OFFLINE)
        self.assertIn(b"BROKER_PORT=1\n", web.OFFLINE)

    def test_render_and_protected_redirects(self):
        # Render the real forms as anonymous GET requests in PHP CLI, with no broker.
        pages = {"version.txt": (200, None, "1.0.12")}
        for path in ["login.php", "register.php"]:
            html = subprocess.check_output(["php", str(ROOT/"sample"/path)],
                                           env=dict(os.environ, REQUEST_METHOD="GET"), text=True)
            pages[path] = (200, None, html)
        for path in ["jobs.php", "plan.php", "dashboard.php"]:
            pages[path] = (302, "login.php", "")
        for path in ["planner.php", "auth-header.php"]:
            pages[path] = (403, None, "")
        with patch.object(web, "get", side_effect=pages.__getitem__):
            web.pages()
            for path, bad in [("login.php", (200, None, "<?php")),
                              ("plan.php", (302, "elsewhere", "")),
                              ("dashboard.php", (200, None, "private")),
                              ("planner.php", (200, None, ""))]:
                with patch.dict(pages, {path: bad}), self.subTest(path=path):
                    with self.assertRaises(RuntimeError):
                        web.pages()


if __name__ == "__main__":
    unittest.main()
