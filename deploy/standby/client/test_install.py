"""Offline checks only. Do not read, install or run real client credentials."""
import importlib.util
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('private_install', Path(__file__).with_name('install.py'))
client = importlib.util.module_from_spec(spec)
spec.loader.exec_module(client)


def fixture(role):
    return json.dumps(dict(user=role, password='1'*64, worker_public='2'*64)).encode()


class Checks(unittest.TestCase):
    def test_credential_boundaries(self):
        record = fixture('aw_web')
        self.assertEqual(client.credential(record, 'aw_web')['user'], 'aw_web')
        with self.assertRaises(RuntimeError):
            client.credential(record, 'aw_collector')
        with self.assertRaises(RuntimeError):
            client.credential(record.replace(b'2222', b'xxxx'), 'aw_web')
        self.assertTrue(all(path.is_file() for path in client.SOURCES.values()))

    def test_permissions(self):
        with TemporaryDirectory() as td:
            path = Path(td)/'aw_web.json'
            path.write_bytes(fixture('aw_web'))
            path.chmod(0o600)
            self.assertEqual(client.read_private(path, os.getuid()), path.read_bytes())
            link = path.with_name('link')
            link.symlink_to(path)
            with self.assertRaises(OSError):
                client.read_private(link, os.getuid())
            path.chmod(0o644)
            with self.assertRaises(RuntimeError):
                client.read_private(path, os.getuid())

    @patch.object(client.os, 'geteuid', return_value=0)
    @patch.object(client.subprocess, 'run')
    def test_drop_privileges(self, run, uid):
        account = SimpleNamespace(pw_uid=101, pw_gid=102, pw_name='test-user')
        run.return_value = SimpleNamespace(returncode=0, stdout=b'good')
        self.assertEqual(client.php(account, 'test.php'), b'good')
        opts = run.call_args.kwargs
        self.assertEqual((opts['user'], opts['group'], opts['extra_groups']), (101, 102, []))
        self.assertEqual(run.call_args.args[0][0], '/usr/bin/php')
        self.assertEqual(len(client.TARGETS['it490server4']), 2)


if __name__ == '__main__':
    unittest.main()
