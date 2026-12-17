"""Use generated dummy values only. No real installs or ownership changes."""
import base64
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import protect


class ProtectionTests(unittest.TestCase):
    def setUp(self):
        self.files = {"cookie": b"0" * 56}
        hashes = {}
        for role in protect.ROLES:
            data = dict(user=role, password="1" * 64)
            if role == "aw_worker":
                data["worker_key"] = "2" * 128
            if role in {"aw_web", "aw_collector"}:
                data["worker_public"] = "2" * 64
            self.files[role+".json"] = json.dumps(data).encode()
            digest = hashlib.sha256(b"salt" + data["password"].encode()).digest()
            hashes[role] = base64.b64encode(b"salt" + digest).decode()
        self.files["hashes.json"] = json.dumps(hashes).encode()

    def test_local_comparisons(self):
        installed = {path: self.files[role+".json"] for role, (path, _) in protect.INSTALLED.items()}
        installed["/var/lib/applyweek-mq/.erlang.cookie"] = self.files["cookie"]
        with patch.object(protect, "installed", lambda path, *args: installed[path]), \
                patch.object(protect.pwd, "getpwnam", return_value=SimpleNamespace(pw_uid=73)):
            for host, (_, names) in protect.HOSTS.items():
                protect.verify(host, {name: self.files[name] for name in names})

    def test_exact_manifest_and_digest(self):
        with self.assertRaises(ValueError):
            protect.verify("it490server2", dict(self.files, extra=b"unknown"))
        worker = self.files["aw_worker.json"]
        self.files["aw_web.json"] = self.files["aw_web.json"].replace(b"1" * 64, b"3" * 64)
        with patch.object(protect, "installed", return_value=worker), self.assertRaises(ValueError):
            protect.verify("it490server2", self.files)

    def test_no_link_traversal(self):
        with tempfile.TemporaryDirectory() as temp, protect.ExitStack() as stack:
            parent = Path(temp).resolve()
            source = parent / "example"
            source.write_bytes(b"example")
            source.chmod(0o600)
            (parent / "alias").symlink_to(source)
            folder = protect.directory(stack, parent)
            owner = {os.getuid()}
            self.assertEqual(protect.read(stack, folder, "example", owner, 0o600)[1], b"example")
            with self.assertRaises(OSError):
                protect.read(stack, folder, "alias", owner, 0o600)
            os.link(source, parent / "other")
            with self.assertRaises(ValueError):
                protect.read(stack, folder, "example", owner, 0o600)


if __name__ == "__main__":
    unittest.main()
